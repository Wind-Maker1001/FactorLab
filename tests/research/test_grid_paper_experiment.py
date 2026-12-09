"""Unified Grid/Controller/Broker/Store research integration evidence."""
from dataclasses import replace
from decimal import Decimal as D
import json

import pandas as pd
import pytest

from factorlab.backtest.fees import FeeRule, FeeSchedule
from factorlab.experiments.grid_paper import deterministic_bars, run_comparison, run_experiment
from factorlab.strategies.grid import GridConfig, GridStrategy
from factorlab.strategies.grid_execution import GridRules
from factorlab.trading.storage import PaperStore
from factorlab.trading.contracts import Market


@pytest.fixture
def inputs():
    return dict(bars=deterministic_bars(),
        config=GridConfig(lower=80, upper=120, levels=4, initial_cash=1000,
            initial_inventory=0, initial_price=100, quantity=2, atr_window=2,
            max_inventory=100, max_cash_committed=1000, max_drawdown=1,
            fee_bps=0, slippage_bps=0, breakout='pause'),
        rules=GridRules(D(1), D('.1'), D('.1'), D('.1'), D(1)),
        capital=1000, fee_rate=D('.001'), slippage=D('.001'), participation=D('.05'))


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def bounded_reference(directory, prices, *, capital=1000, volume=100,
                      target='1', maximum='.1', step='.01'):
    times = pd.date_range('2026-01-01', periods=len(prices), freq='h', tz='UTC')
    bars = [dict(id=f'synthetic-{i}', time=time.isoformat(), price=price, close=price,
                 high=price+1, low=price-1, volume=volume, completed_bar=True)
            for i, (time, price) in enumerate(zip(times, prices))]
    config = GridConfig(lower=160, upper=240, levels=8, initial_cash=1000,
        initial_inventory=0, initial_price=200, quantity=1, max_inventory=1,
        max_cash_committed=1000, max_drawdown=1, breakout='pause')
    rules = GridRules(D('.01'), D(step), D('.01'), D('.01'), D(5))
    run_experiment(directory, bars=bars, config=config, rules=rules,
        capital=capital, fee_rate=D('.0004'), slippage=D('.0006'), participation=D('.01'),
        market=Market.BINANCE_USDM, instrument_id='SYNTHETIC', interval='1h',
        buy_hold=True, reference_budget=dict(max_inventory=target, max_order=maximum))
    return read_json(directory / 'result.json'), pd.read_csv(directory / 'daily.csv')


def test_bounded_reference_uses_first_closed_price_not_future(tmp_path):
    first, nav = bounded_reference(tmp_path / 'first', [200, 199, 198, 205])
    changed, _ = bounded_reference(tmp_path / 'changed', [200, 1500, 3000, 5000])
    for result in (first, changed):
        quantities = [D(order['intent']['quantity']) for order in result['orders'].values()]
        assert len(quantities) == 10
        assert max(quantities) <= D('.1')
        assert sum(quantities) == D(1)
    assert nav.inventory.max() <= 1
    assert nav.inventory.iloc[0] == 0
    assert nav.inventory.iloc[1] == 1
    fills = pd.read_csv(tmp_path / 'first/trades.csv')
    assert len(fills) == 10
    assert fills.execution_date.eq('2026-01-01T01:00:00+00:00').all()


def test_bounded_reference_rounding_and_shared_volume(tmp_path):
    result, nav = bounded_reference(tmp_path / 'budget', [200, 199, 198], capital=150)
    quantity = (D(150)/(D(200)*D('1.0006')*D('1.0004'))) // D('.01') * D('.01')
    assert sum(D(order['intent']['quantity']) for order in result['orders'].values()) == quantity
    assert nav.committed.max() <= 150
    _, partial = bounded_reference(tmp_path / 'partial', [200, 199, 198, 197], volume=5)
    assert partial.inventory.tolist() == pytest.approx([0, .05, .1, .15])


@pytest.mark.parametrize('target,maximum,step,capital,legal', [
    ('.11', '.10', '.01', 100, True), ('1', '.10', '.01', 23, True),
    ('.10', '.10', '.01', 100, True), ('.02', '.10', '.01', 100, False),
    ('.11', '.02', '.01', 100, False), ('.05', '.04', '.01', 100, False),
])
def test_bounded_reference_exact_legal_partition(tmp_path, target, maximum, step, capital, legal):
    if not legal:
        with pytest.raises(ValueError, match='bounded reference'):
            bounded_reference(tmp_path / 'reference', [200, 200], capital=capital,
                              target=target, maximum=maximum, step=step)
        return
    result, nav = bounded_reference(tmp_path / 'reference', [200, 200], capital=capital,
                                    target=target, maximum=maximum, step=step)
    intents = [order['intent'] for order in result['orders'].values()]
    quantities = [D(intent['quantity']) for intent in intents]
    expected = min(D(target), D(capital)/(D(200)*D('1.0006')*D('1.0004')))
    assert sum(quantities, D(0)) == expected // D(step) * D(step)
    assert all(q % D(step) == 0 and D('.01') <= q <= D(maximum) for q in quantities)
    assert all(D(intent['quantity']) * D(intent['limit_price']) >= D(5) for intent in intents)
    assert sum(D(intent['quantity']) * D(intent['limit_price']) * D('1.0004')
               for intent in intents) <= D(capital)
    assert nav.committed.max() <= capital


def test_four_arm_authoritative_receipts(tmp_path, inputs, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError('legacy matching engine must not execute')
    monkeypatch.setattr(GridStrategy, 'on_event', forbidden)
    results = run_comparison(tmp_path/'runs', **inputs)
    assert [result.name for result in results] == ['no-trade', 'arithmetic', 'geometric', 'atr']
    assert (tmp_path/'runs'/'comparison.csv').exists()
    baseline = pd.read_csv(tmp_path/'runs'/'no-trade'/'daily.csv')
    assert baseline.strategy_nav.eq(1).all()
    for result in results[1:]:
        directory = tmp_path/'runs'/result.name
        trades = pd.read_csv(directory/'trades.csv')
        daily = pd.read_csv(directory/'daily.csv')
        assert len(trades) > 0
        assert (trades.executed_shares <= 1).all()
        assert trades.fee.tolist() == pytest.approx((trades.trade_notional*.001).tolist())
        assert daily.transaction_cost.sum() == pytest.approx(trades.transaction_cost.sum())
        assert daily.turnover.sum() == pytest.approx(trades.trade_notional.sum()/1000)
        store = PaperStore(directory/'paper.sqlite')
        try:
            events = list(store.order_events())
            fill_ids = {event.event_id for _, event in events if event.fill_price is not None}
            assert set(trades.event_id) <= fill_ids
            assert store.load().positions.get('GRIDUSD') is not None or daily.inventory.iloc[-1] == 0
        finally:
            store.db.close()
        assert 'trades' in result.tables and result.receipts


def test_five_price_grid_path_and_authoritative_equity(tmp_path, inputs):
    bars = deterministic_bars()[:5]
    for bar, price in zip(bars, [100, 90, 100, 110, 100]):
        bar.update(price=price, close=price, high=price+2, low=price-2)
    config = replace(inputs['config'], initial_inventory=2, quantity=1)
    run_experiment(tmp_path/'run', **(inputs | dict(bars=bars, config=config,
                   slippage=0, participation=1)))
    trades = pd.read_csv(tmp_path/'run'/'trades.csv')
    assert trades.side.tolist() == ['BUY', 'SELL', 'SELL', 'BUY']
    assert trades.execution_price.tolist() == [90, 100, 110, 100]
    assert trades.grid_level.tolist() == [1, 2, 3, 2]
    assert pd.to_datetime(trades.event_time, utc=True).dt.hour.eq(23).all()
    assert trades.cumulative_filled_quantity.eq(1).all()
    result = read_json(tmp_path/'run'/'result.json')
    assert result['final']['inventory'] == 2
    assert result['final']['cash'] == pytest.approx(819.6)
    assert result['final']['equity'] == pytest.approx(1019.6)
    assert result['totals']['fees'] == pytest.approx(.4)
    assert result['totals']['turnover'] == pytest.approx(.4)


def test_clipped_execution_receipts_use_confirmed_not_candidate_quantity(tmp_path, inputs):
    config = replace(inputs['config'], max_turnover=.135)
    run_experiment(tmp_path/'run', **(inputs | dict(config=config, slippage=0, participation=1)))
    trades = pd.read_csv(tmp_path/'run'/'trades.csv')
    assert trades.executed_shares.tolist() == [1.5]
    assert trades.trade_notional.sum() == 135
    assert trades.fee.sum() == pytest.approx(.135)
    result = read_json(tmp_path/'run'/'result.json')
    assert result['final']['inventory'] == 1.5
    assert result['totals']['turnover'] == .135
    assert result['totals']['risk_triggers'] == 1
    manifest = read_json(tmp_path/'run'/'manifest.json')
    assert manifest['provenance']['code']['commit']
    assert manifest['window']['bars'] == len(inputs['bars'])
    assert 'bars' not in manifest


def test_later_bar_only_and_shared_budget(tmp_path, inputs):
    inputs['bars'] = inputs['bars'][:3]
    run_experiment(tmp_path/'run', **inputs)
    trades = pd.read_csv(tmp_path/'run'/'trades.csv')
    assert not trades.execution_date.eq(inputs['bars'][0]['time']).any()
    assert (trades.groupby('execution_date').executed_shares.sum() <= 1).all()


def test_zero_participation_and_window(tmp_path, inputs):
    result = run_experiment(tmp_path/'run', **(inputs | dict(participation=0,
        start=inputs['bars'][2]['time'], end=inputs['bars'][5]['time'])))
    assert len(result.tables['daily']) == 4
    assert result.tables['trades'].empty
    assert result.tables['daily'].strategy_nav.eq(1).all()


def test_fee_estimate_is_not_broker_minimum(tmp_path, inputs):
    schedule = FeeSchedule([FeeRule('1900-01-01', commission_bps=0,
                                   minimum_commission_cny=.01, slippage_bps=0)])
    run_experiment(tmp_path/'run', **(inputs | dict(fee_rate=D('.00001'), slippage=0)), fee_estimate=schedule)
    result = read_json(tmp_path/'run'/'result.json')
    trades = pd.read_csv(tmp_path/'run'/'trades.csv')
    assert trades.fee.max() < .01
    assert result['execution']['actual_fee_model'] == 'proportional'
    assert D(result['fee_budget']['estimate_minus_actual']) > 0


def test_usdm_endowment_uses_wallet_and_collateral_not_spot_cash(tmp_path, inputs):
    config = replace(inputs['config'], initial_inventory=2)
    run_experiment(tmp_path/'run', **(inputs | dict(config=config, no_trade=True,
                   market=Market.BINANCE_USDM, instrument_id='NVDAUSDT')))
    daily = pd.read_csv(tmp_path/'run'/'daily.csv')
    assert daily.cash.eq(1000).all()
    assert daily.committed.eq(200).all()
    assert daily.equity.iloc[1] == 980
    assert daily.strategy_nav.tolist() == daily.benchmark_nav.tolist()


def test_endowed_inventory_and_determinism(tmp_path, inputs):
    config = replace(inputs['config'], initial_inventory=2)
    for name in ('a', 'b'):
        run_experiment(tmp_path/name, **(inputs | dict(config=config, no_trade=True)))
    assert (tmp_path/'a'/'daily.csv').read_bytes() == (tmp_path/'b'/'daily.csv').read_bytes()
    daily = pd.read_csv(tmp_path/'a'/'daily.csv')
    assert daily.cash.eq(800).all()
    assert daily.inventory.eq(2).all()
    assert daily.equity.iloc[1] == 980


@pytest.mark.parametrize('change', [dict(participation=2), dict(slippage=1), dict(fee_rate=-1),
                                   dict(capital=0), dict(start='2030-01-01')])
def test_invalid_inputs(tmp_path, inputs, change):
    with pytest.raises(ValueError):
        run_experiment(tmp_path/'run', **(inputs | change))


def hourly_inputs(inputs):
    bars = [dict(bar, time=time.isoformat()) for bar, time in zip(
        inputs['bars'], pd.date_range('2026-01-01', periods=len(inputs['bars']), freq='h', tz='UTC'))]
    return inputs | dict(bars=bars, interval='1h', market=Market.BINANCE_USDM)


def test_hourly_causality_ledger_and_reproduction(tmp_path, inputs):
    from factorlab.experiments.grid_empirical import summarize
    args = hourly_inputs(inputs)
    for name in ('a', 'b'):
        run_experiment(tmp_path/name, **args)
    assert (tmp_path/'a'/'daily.csv').read_bytes() == (tmp_path/'b'/'daily.csv').read_bytes()
    assert (tmp_path/'a'/'trades.csv').read_bytes() == (tmp_path/'b'/'trades.csv').read_bytes()
    trades = pd.read_csv(tmp_path/'a'/'trades.csv')
    assert len(trades) > 0
    events = pd.to_datetime(trades.event_time, utc=True)
    assert events.min() >= pd.Timestamp(args['bars'][1]['time']) + pd.Timedelta(minutes=59)
    assert events.dt.minute.eq(59).all()
    assert events.dt.second.eq(59).all()
    result = summarize(tmp_path/'a')
    assert result['ledger_reconciled']
    assert result['fees'] == pytest.approx(trades.fee.sum())
    assert result['turnover'] == pytest.approx(trades.trade_notional.sum()/1000)
    assert result['net_pnl'] == pytest.approx(result['realized_gross']+result['unrealized']-result['fees'])


@pytest.mark.parametrize('case', ['duplicate', 'regression', 'naive', 'unfinished'])
def test_invalid_hourly_timeline(tmp_path, inputs, case):
    args = hourly_inputs(inputs)
    bars = args['bars']
    if case == 'duplicate':
        bars[1]['time'] = bars[0]['time']
    elif case == 'regression':
        bars[0], bars[1] = bars[1], bars[0]
    elif case == 'naive':
        for bar in bars:
            bar['time'] = bar['time'].replace('+00:00', '')
    else:
        bars[0]['completed_bar'] = False
    with pytest.raises(ValueError):
        run_experiment(tmp_path/'bad', **args)


def test_hourly_gap_is_not_filled(tmp_path, inputs):
    args = hourly_inputs(inputs)
    args['bars'].pop(2)
    run_experiment(tmp_path/'run', **args)
    nav = pd.read_csv(tmp_path/'run'/'daily.csv')
    assert len(nav) == len(args['bars'])
    assert pd.to_datetime(nav.date, utc=True).tolist() == [pd.Timestamp(bar['time']) for bar in args['bars']]


def test_hourly_future_ohlc_cannot_change_earlier_output(tmp_path, inputs):
    args = hourly_inputs(inputs)
    args['config'] = replace(args['config'], mode='atr')
    run_experiment(tmp_path/'past', **args)
    altered = [dict(bar) for bar in args['bars']]
    for bar in altered[6:]:
        bar.update(high=1000, low=1)
    run_experiment(tmp_path/'future', **(args | dict(bars=altered)))
    before = pd.read_csv(tmp_path/'past'/'daily.csv').iloc[:6]
    after = pd.read_csv(tmp_path/'future'/'daily.csv').iloc[:6]
    pd.testing.assert_frame_equal(before, after)


def test_hourly_buy_hold_is_funded_and_later_bar_only(tmp_path, inputs):
    args = hourly_inputs(inputs)
    run_experiment(tmp_path/'hold', **args, buy_hold=True)
    trades = pd.read_csv(tmp_path/'hold'/'trades.csv')
    nav = pd.read_csv(tmp_path/'hold'/'daily.csv')
    assert trades.side.eq('BUY').all()
    assert not trades.execution_date.eq(args['bars'][0]['time']).any()
    assert nav.available.ge(0).all()
    assert nav.inventory.iloc[-1] > 0
    assert nav.committed.max() <= 1000


def test_hourly_window_utc_bounds_and_daily_evaluation(tmp_path, inputs):
    args = hourly_inputs(inputs)
    result = run_experiment(tmp_path/'window', **args,
        start='2026-01-01T02:00:00', end='2026-01-01T05:00:00Z',
        data_identity={'data_version': 'fixture'})
    nav = pd.read_csv(tmp_path/'window'/'daily.csv')
    assert len(nav) == 4
    assert pd.Timestamp(nav.date.iloc[0]) == pd.Timestamp('2026-01-01T02:00:00Z')
    assert len(result.tables['daily']) == 1
    assert result.context.periods_per_year == 365
    assert result.context.source_kind == 'REAL_CANDIDATE'

