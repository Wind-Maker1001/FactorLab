"""Frozen source identity and confirmed, bounded risk liquidation regressions."""
from dataclasses import replace
import json

import pandas as pd
import pytest

from factorlab.experiments.grid_fifo import attribution
from factorlab.experiments.grid_paper import D, run_experiment
from factorlab.trading.contracts import Market
from factorlab.strategies.grid import GridConfig
from factorlab.strategies.grid_execution import GridRules




def hourly_bars(prices, volume=100):
    return [dict(id=f'fixture-{i}', time=time.isoformat(), price=price, close=price,
                 high=price+1, low=price-1, volume=volume, completed_bar=True)
            for i, (time, price) in enumerate(zip(
                pd.date_range('2050-01-01', periods=len(prices), freq='h', tz='UTC'), prices))]


def liquidation(directory, prices, *, volume=100, cap=D('.1')):
    config = GridConfig(lower=164, upper=244, levels=8, initial_cash=1000,
        initial_inventory=0, initial_price=204, quantity=10, max_inventory=100,
        max_cash_committed=1000, atr_window=72, atr_multiplier=1,
        rebuild_threshold=2, min_rebuild_interval=72, max_turnover=10,
        max_drawdown=.2, fee_bps=4, slippage_bps=6, breakout='pause')
    rules = GridRules(D('.01'), D('.01'), D('.01'), D('.01'), D(5))
    bars = hourly_bars(prices, volume if isinstance(volume, int) else 100)
    if not isinstance(volume, int):
        for bar, size in zip(bars, volume):
            bar['volume'] = size
    run_experiment(directory, bars=bars,
        config=replace(config, breakout='exit'), rules=rules,
        capital=1000, fee_rate=D('.0004'), slippage=D('.0006'), participation=D('.01'),
        market=Market.BINANCE_USDM, instrument_id='BINANCE:USDM:GRIDUSDT', interval='1h',
        max_exit_quantity=cap)
    result = json.loads((directory / 'result.json').read_text())
    nav = pd.read_csv(directory / 'daily.csv')
    fifo = attribution(directory)['summary']
    assert abs(fifo['reconciliation_residual']) <= D('1e-8')
    assert abs(fifo['reported_equity_difference']) <= D('1e-8')
    return result, nav, fifo


@pytest.mark.parametrize('prices,volume', [
    ([180, 170, 160, 159, 158], 100),
    ([204, 190, 180, 170, 160, 159, 158, 157, 156, 155, 154], 100),
    ([204, 190, 190, 180, 180, 170, 170, 160] + [159] * 16, 5),
])
def test_bounded_risk_exits_follow_real_fills(tmp_path, prices, volume):
    result, nav, fifo = liquidation(tmp_path / 'run', prices, volume=volume)
    orders = result['orders']
    exits = {k: o for k, o in orders.items() if o['purpose'] == 'RISK_EXIT'}
    assert exits
    assert all(D(o['intent']['quantity']) <= D('.1') for o in orders.values())
    trades = pd.read_csv(tmp_path / 'run/trades.csv')
    buys = trades[trades.side == 'BUY']
    if len(prices) > 5:
        assert buys.executed_shares.sum() >= .3
        assert len(exits) >= 3
    assert result['final']['inventory'] == 0
    assert result['final']['state'] == 'EXITED'
    assert nav.inventory.between(0, 1).all()
    assert nav.committed.max() <= 1000
    # Each exit is submitted only after its predecessor's terminal confirmation.
    previous_fill = None
    for key, order in exits.items():
        fills = trades[trades.order_id == key]
        assert D(order['cumulative_filled_quantity']) == D(order['intent']['quantity'])
        assert fills.executed_shares.sum() == pytest.approx(float(D(order['intent']['quantity'])))
        if previous_fill is not None:
            assert pd.to_datetime(fills.event_time, utc=True).min() > previous_fill
        previous_fill = pd.to_datetime(fills.event_time, utc=True).max()
        remaining = D(order['intent']['quantity'])
        for quantity in fills.executed_shares:
            assert 0 < D(quantity) <= remaining
            remaining -= D(quantity)
        assert remaining == 0
    assert fifo['risk_exit']['quantity'] > 0
    if volume == 5:
        assert trades[trades.order_id.isin(exits)].groupby('order_id').size().max() >= 2


def test_bounded_exit_partitions_without_creating_illegal_tail(tmp_path):
    result, _, _ = liquidation(tmp_path / 'partition',
        [204, 190, 190, 180, 180, 170] + [70] * 12, volume=[5] * 6 + [100] * 12)
    exits = [o for o in result['orders'].values() if o['purpose'] == 'RISK_EXIT']
    assert [D(o['intent']['quantity']) for o in exits] == [D('.10'), D('.09'), D('.08'), D('.08')]
    assert all(D(o['intent']['quantity']) * 70 >= 5 for o in exits)
    assert result['final']['state'] == 'EXITED'
    assert result['final']['inventory'] == 0


def test_untradeable_exit_keeps_real_inventory(tmp_path):
    result, nav, fifo = liquidation(tmp_path / 'dust', [204, 190, 180, 170, 10, 10, 10])
    assert result['final']['inventory'] >= .3
    assert result['final']['state'] == 'EXITING'
    assert result['final']['state_reason'] == 'RISK_EXIT_FILTERS'
    assert not any(o['purpose'] == 'RISK_EXIT' for o in result['orders'].values())
    assert nav.inventory.iloc[-1] > 0
    assert fifo['residual']['quantity'] > 0


def test_unconstrained_r03_exit_preserves_aggregate_order(tmp_path):
    result, _, _ = liquidation(tmp_path / 'legacy', [204, 190, 180, 170, 160, 159, 158], cap=None)
    exits = [o for o in result['orders'].values() if o['purpose'] == 'RISK_EXIT']
    assert any(D(o['intent']['quantity']) > D('.1') for o in exits)
    assert result['final']['state'] == 'EXITED'
