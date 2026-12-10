"""Synthetic causal counterexamples for the package/engine research boundary."""
from dataclasses import asdict
from decimal import Decimal
import json
from pathlib import Path

import pandas as pd
import pytest

from factorlab.research.strategy_package_replay import run_replay, validate_definition
from factorlab.strategies.package import build_package, install_package
from factorlab.strategies.protocol import StrategySpecV2


def fixture(tmp_path, market='us_equity', decision_kind='target_weights', partial=False,
            trade_mode='normal', historical_targets=False):
    us = market == 'us_equity'
    currency, code = ('USD', 'US') if us else ('CNY', 'CN')
    identity = 'ALPACA_US_EQUITY' if us else 'CHINA_ASHARE'
    symbols = ['ONE', 'TWO'] if us else ['600000.SH', '600001.SH']
    data = dict(data_types=['closed_bar'], history_limit=2, historical_observations=True,
                warmup_bars=1, references={'REGIME': {'feature': dict(source='features', history_limit=1)}})
    schedule = dict(kind='calendar', calendar_id='synthetic', timezone='UTC', event='close')
    state = dict(version='1', migration='reset', from_versions=[])
    capital = dict(currency=currency, requested=Decimal('10000'))
    execution = dict(order_types=['MARKET'], time_in_force=['DAY'], shorting=False,
                     fractional_quantities=False, reduce_only=False)
    spec = StrategySpecV2('causal', '1', identity, 'research', symbols, decision_kind,
                          data, schedule, state, capital, execution)
    source = tmp_path / 'source'
    source.mkdir()
    # A future bar/reference must never select TWO; projections are consumed by
    # the actual strategy worker rather than independently fabricated targets.
    (source / 'strategy.py').write_text('''from decimal import Decimal
from factorlab.strategies.protocol import StrategySpecV2, DecisionV2
class Strategy:
    def describe(self):
        return StrategySpecV2(**SPEC)
    def decide(self, event, state):
        assert len(event['symbols'][SYMBOLS[0]]['history']['closed_bar']) <= 2
        assert event['references']['REGIME']['observations']['feature']['payload']['value'] == 0
        assert event['account']['available_cash'] <= event['account']['cash']
        count = state.get('count', 0) + 1
        targets = {s: Decimal('0.8') if i == 0 and count <= 2 else Decimal(0) for i, s in enumerate(SYMBOLS)}
        if PARTIAL:
            targets.pop(SYMBOLS[-1])
        if MODE == 'hold' or (event['historical'] and not HISTORICAL_TARGETS):
            targets = {}
        elif MODE == 'below_lot':
            targets = {s: Decimal('0.000001') for s in SYMBOLS}
        return DecisionV2(KIND, targets=targets, state={'count': count})
SPEC = ''' + repr(asdict(spec)) + '\nSYMBOLS = ' + repr(symbols) + '\nKIND = ' + repr(decision_kind) + '\nPARTIAL = ' + repr(partial) + '\nMODE = ' + repr(trade_mode)
        + '\nHISTORICAL_TARGETS = ' + repr(historical_targets), encoding='utf-8')
    archive = tmp_path / 'strategy.zip'
    requirements = {key: asdict(spec)[key] for key in ('data', 'schedule', 'state', 'capital', 'execution')}
    requirements['capital']['requested'] = '10000'
    manifest = build_package(source, dict(schema_version=2, interface='FACTORLAB_DECISION_V2',
        strategy_id=spec.strategy_id, strategy_version='1', market=identity, account_id='research',
        symbols=symbols, execution_mode=decision_kind,
        requirements=requirements,
        code_commit='a' * 40, entrypoint='strategy:Strategy', files={'strategy.py': ''},
        configuration={}, dependencies=[], evidence={'synthetic': True}, migration='wait_flat'), archive)
    release, _ = install_package(archive, tmp_path / 'releases')
    dates = pd.bdate_range('2026-11-16', periods=8)
    sessions = [dict(date=str(day.date()), open=day.strftime('%Y-%m-%dT14:00:00Z'),
                     close=day.strftime('%Y-%m-%dT21:00:00Z')) for day in dates]
    rows = [dict(date=str(day.date()), instrument_id=symbol, raw_open=10. if i < 3 else 12.,
                 raw_close=10. if i < 2 else 12., halted=False,
                 no_price_limit=True, volume=100000.)
            for i, day in enumerate(dates) for symbol in symbols]
    securities = [dict(instrument_id=s, symbol=s, market=code, exchange='XNYS' if us else 'XSHG',
        asset_class='equity', currency=currency, security_type='common_stock',
        listing_date='2020-01-01', delisting_date=None, valid_from='2020-01-01', valid_to=None,
        available_at='2020-01-01T00:00:00Z', source_identity='synthetic', evidence='synthetic', board='main')
        for s in symbols]
    values = dict(bars=rows, securities=securities,
        calendar=dict(market=code, timezone='UTC', version='synthetic', sessions=sessions),
        fees=dict(version='synthetic', periods=[dict(start='2020-01-01', end='2030-01-01', buy_bps=10, sell_bps=10)]),
        actions=dict(version='synthetic', coverage_start='2026-11-16', coverage_end='2026-11-25',
                     instrument_ids=symbols, events=[]),
        benchmark=[dict(date=str(day.date()), benchmark_nav=1.) for day in dates[1:5]],
        reference_observations={'REGIME': {'feature': [
            dict(observed_at='2026-11-16T20:00:00Z', effective_at='2026-11-16T20:00:00Z', source='features',
                 payload=dict(known_at='2026-11-16T20:00:00Z', provenance={'fixture': 'synthetic'}, value=0)),
            dict(observed_at='2027-01-01T00:00:00Z', effective_at='2026-11-16T20:00:00Z', source='features',
                 payload=dict(known_at='2027-01-01T00:00:00Z', provenance={'fixture': 'future'}, value=1))]}})
    inputs = {}
    for key, value in values.items():
        path = tmp_path / (key + '.json')
        path.write_text(json.dumps(value), encoding='utf-8')
        inputs[key] = path
    definition = dict(schema_version=1, package_id=manifest['package_id'], market=market, symbols=symbols,
        window=dict(start='2026-11-17T00:00:00Z', end='2026-11-20T23:59:59Z', warmup_start='2026-11-16T00:00:00Z'),
        account=dict(initial_cash=10000., currency=currency),
        execution=dict(schedule='previous_close_next_open', gross_cap=.8),
        data=dict(source_kind='SYNTHETIC', source_id='fixture', data_version='1'),
        evaluation=dict(benchmark='benchmark'), output_level='full')
    return release, definition, inputs


@pytest.mark.parametrize('market', ['us_equity', 'china_ashare'])
def test_forward_cash_engine_warmup_reference_and_resume(tmp_path, market, monkeypatch):
    release, definition, inputs = fixture(tmp_path, market)
    out = tmp_path / 'out'
    summary = run_replay(release, definition, inputs, out)
    trades = pd.read_parquet(out / 'trades.parquet')
    assert trades.date.min() == pd.Timestamp('2026-11-18')
    assert trades.iloc[0].price == 10.
    assert (trades.fee > 0).all()
    assert summary['warmup_decisions'] == 1
    assert summary['trades'] == 2
    assert summary['metrics']['number_of_trades']['value'] == 2
    assert summary['metrics']['total_transaction_cost']['value'] == pytest.approx(trades.fee.sum())
    assert summary['metrics']['average_holdings']['value'] > 0
    assert summary['final_cash'] > 10000
    events = json.loads((out / 'events.json').read_text())
    assert [event['historical'] for event in events] == [True, False, False, False, False]
    assert events[2]['account']['positions'][definition['symbols'][0]]['quantity'] > 0
    if market == 'us_equity':
        assert events[3]['account']['unsettled_cash'] > 0
        assert events[3]['account']['available_cash'] < events[3]['account']['cash']
    from factorlab.strategies.loader import LoadedStrategy
    monkeypatch.setattr(LoadedStrategy, 'decide', lambda *args: pytest.fail('committed decision repeated'))
    with (out / 'decision_receipts.jsonl').open('ab') as journal:
        journal.write(b'{"interrupted":')
    resumed = run_replay(release, definition, inputs, out)
    assert resumed.pop('performance')['new_worker_decisions'] == 0
    summary.pop('performance')
    assert resumed == summary
    changed = json.loads(inputs['bars'].read_text())
    changed[-1]['raw_close'] = 999
    inputs['bars'].write_text(json.dumps(changed))
    with pytest.raises(ValueError, match='checkpoint.*identity mismatch'):
        run_replay(release, definition, inputs, out)


@pytest.mark.parametrize('labels', [[100, 101, 102, 103], [3, 0, 2, 1]])
def test_benchmark_initialization_is_positional(tmp_path, labels):
    release, definition, inputs = fixture(tmp_path)
    benchmark = pd.read_json(inputs['benchmark'])
    benchmark['benchmark_nav'] = [1.1, 1.21, 1.089, 1.1979]
    benchmark.index = labels
    inputs['benchmark'] = tmp_path / 'benchmark.parquet'
    benchmark.to_parquet(inputs['benchmark'])
    out = tmp_path / 'out'
    run_replay(release, definition, inputs, out)
    daily = pd.DataFrame(json.loads((out / 'evaluation.json').read_text())['tables']['daily']['data'])
    assert daily.benchmark_return.tolist() == pytest.approx([.1, .1, -.1, .1])
    assert daily.benchmark_nav.tolist() == pytest.approx(benchmark.benchmark_nav.tolist())


def test_turnover_uses_prior_nav_opening_equity(tmp_path):
    release, definition, inputs = fixture(tmp_path)
    out = tmp_path / 'out'
    summary = run_replay(release, definition, inputs, out)
    daily = pd.DataFrame(json.loads((out / 'evaluation.json').read_text())['tables']['daily']['data'])
    trades = pd.read_parquet(out / 'trades.parquet')
    nav = pd.read_parquet(out / 'nav.parquet')
    gross = (trades.quantity.abs() * trades.price).groupby(trades.date).sum()
    expected = nav.date.map(gross).fillna(0.) / (nav.nav.shift(1, fill_value=1.) * 10000.)
    assert daily.turnover.tolist() == pytest.approx(expected.tolist())
    assert summary['metrics']['portfolio_turnover']['value'] == pytest.approx(expected.sum())
    assert expected.sum() != pytest.approx(gross.sum() / 10000.)
    evaluation = json.loads((out / 'evaluation.json').read_text())
    assert evaluation['metadata']['metric_conventions']['portfolio_turnover'] == 'SUM_BUY_PLUS_SELL_OVER_PRIOR_NAV'
    assert trades.side.tolist() == ['buy', 'sell']
    assert (daily.turnover == 0).any()


def test_recovery_after_initial_journal_creation(tmp_path, monkeypatch):
    from factorlab.research import strategy_package_replay as replay
    release, definition, inputs = fixture(tmp_path)
    out = tmp_path / 'out'
    save = replay._save

    def interrupted_save(path, value):
        if path.name == 'checkpoint.json':
            assert (out / 'decision_receipts.jsonl').exists()
            raise InterruptedError('initial checkpoint publication interrupted')
        save(path, value)

    with monkeypatch.context() as patch:
        patch.setattr(replay, '_save', interrupted_save)
        with pytest.raises(InterruptedError):
            run_replay(release, definition, inputs, out)
    assert run_replay(release, definition, inputs, out)['trades'] == 2


def test_callback_rejects_overlapping_execution_session(tmp_path):
    release, definition, inputs = fixture(tmp_path)
    calendar = json.loads(inputs['calendar'].read_text())
    calendar['sessions'][2]['open'] = '2026-11-17T20:00:00Z'
    inputs['calendar'].write_text(json.dumps(calendar))
    with pytest.raises(ValueError, match='signal must precede execution session open'):
        run_replay(release, definition, inputs, tmp_path / 'out')


def test_research_ashare_identity_does_not_authorize_alpaca_orders():
    from factorlab.integrations.alpaca.models import order_parameters
    from factorlab.trading.contracts import Market, OrderIntent, OrderType, Side
    intent = OrderIntent(Market.CHINA_ASHARE, '600000', Side.BUY, OrderType.MARKET,
                         Decimal(100), None, 'research-only')
    with pytest.raises(ValueError, match='Alpaca market identity required'):
        order_parameters(intent, {})


def test_capabilities_refused_before_worker(tmp_path, monkeypatch):
    release, definition, inputs = fixture(tmp_path, decision_kind='orders')
    from factorlab.strategies.loader import LoadedStrategy
    monkeypatch.setattr(LoadedStrategy, 'from_strategy_package', lambda *args, **kwargs: pytest.fail('unsupported worker invoked'))
    with pytest.raises(ValueError, match='unsupported decision capability'):
        run_replay(release, definition, inputs, tmp_path / 'out')
    definition['market'] = 'binance_usdm'
    with pytest.raises(ValueError, match='Binance funding/grid'):
        validate_definition(definition)


def test_partial_targets_are_explicitly_unsupported(tmp_path):
    release, definition, inputs = fixture(tmp_path, partial=True)
    with pytest.raises(ValueError, match='unsupported partial-target capability'):
        run_replay(release, definition, inputs, tmp_path / 'out')


def test_gross_cap_and_future_knowledge_are_not_silent(tmp_path):
    release, definition, inputs = fixture(tmp_path)
    definition['execution']['gross_cap'] = .5
    with pytest.raises(ValueError, match='gross_cap'):
        run_replay(release, definition, inputs, tmp_path / 'cap')
    definition['execution']['gross_cap'] = .8
    rows = json.loads(inputs['bars'].read_text())
    for row in rows:
        row['available_at'] = row['date'] + 'T21:00:00Z'
    rows[0]['available_at'] = '2027-01-01T00:00:00Z'
    inputs['bars'].write_text(json.dumps(rows))
    with pytest.raises(ValueError, match='noncausal observation'):
        run_replay(release, definition, inputs, tmp_path / 'future')


def test_persistent_research_worker_matches_one_shot_and_preserves_production_default(tmp_path):
    from factorlab.strategies.loader import LoadedStrategy

    release, definition, inputs = fixture(tmp_path)
    prod = LoadedStrategy.from_strategy_package(release, trusted=True)
    try:
        assert prod._persistent is False
    finally:
        prod.close()

    oneshot_out = tmp_path / 'oneshot'
    persist_out = tmp_path / 'persistent'
    oneshot = run_replay(release, definition, inputs, oneshot_out, persistent_worker=False)
    persist = run_replay(release, definition, inputs, persist_out, persistent_worker=True)

    assert oneshot['performance']['worker_mode'] == 'one_shot_worker'
    assert persist['performance']['worker_mode'] == 'persistent_research_worker'
    # Verify exact numerical and decision parity across every retained artifact.
    for table in ('nav', 'trades', 'positions', 'rejections'):
        pd.testing.assert_frame_equal(
            pd.read_parquet(oneshot_out / (table + '.parquet')),
            pd.read_parquet(persist_out / (table + '.parquet')),
        )
    assert json.loads((oneshot_out / 'decisions.json').read_text()) == json.loads((persist_out / 'decisions.json').read_text())
    assert json.loads((oneshot_out / 'evaluation.json').read_text()) == json.loads((persist_out / 'evaluation.json').read_text())
    oneshot.pop('performance')
    persist.pop('performance')
    assert oneshot == persist
