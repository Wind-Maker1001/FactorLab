"""Actual-account integration for frozen hourly regime schedules."""
import numpy as np
import pandas as pd
import pytest

from factorlab.experiments.grid_paper import run_experiment
from factorlab.research.cross_sectional_data import ResearchPanel
from factorlab.research.multi_mechanism_execution import replay
from factorlab.research.regime_replay import RegimeReplay
from factorlab.strategies.grid import GridConfig
from factorlab.strategies.grid_execution import GridRules
from factorlab.trading.contracts import Market
from decimal import Decimal


@pytest.fixture
def study():
    index = pd.date_range('2026-01-01', periods=264, freq='h', tz='UTC')
    # Full signal warmup followed by executable Grid oscillations.
    prices = np.r_[100 + np.arange(192) * .02,
                   np.tile([103.82, 98., 94., 98., 104., 109., 104., 98.], 9)]
    bars = pd.DataFrame(dict(open=prices, high=prices+1, low=prices-1,
                             close=prices, volume=1000.), index=index)
    funding = pd.DataFrame(dict(timestamp=index[::8], rate=.0001, mark=prices[::8]))
    metadata = {'BTCUSDT': {'contract': {'filters': [
        dict(filterType='LOT_SIZE', stepSize='0.01', minQty='0.01'),
        dict(filterType='PRICE_FILTER', tickSize='0.01'),
        dict(filterType='MIN_NOTIONAL', notional='1')]}}}
    panel = ResearchPanel({'BTCUSDT': bars}, {'BTCUSDT': funding}, metadata, [])
    spec = dict(symbols=['BTCUSDT'], grid_symbol='BTCUSDT',
        signal_candidates=['dual_ma_24_168', 'time_momentum_24_168'],
        folds=[dict(train=[index[0], index[191]], test=[index[192], index[-1]])],
        execution=dict(capital=1000., fee_rate=.001, slippage_bps=2.,
                       participation=1., rebalance_hours=1),
        grid=dict(order_capital_fraction=.1, inventory_capital_fraction=.8,
                  half_width=.2, levels=8, max_turnover=1000., max_drawdown=.9,
                  breakout='pause'))
    return RegimeReplay(panel, spec), index[192], index[-1] + pd.Timedelta(hours=1)


def assert_wallet_conservation(result, capital=1000.):
    quantity = cost = realized = 0.
    for fill in result.fills.itertuples():
        size = getattr(fill, 'quantity', getattr(fill, 'executed_shares', None))
        price = getattr(fill, 'price', getattr(fill, 'execution_price', None))
        if str(fill.side).upper() == 'BUY':
            cost += size * price
            quantity += size
        else:
            entry = cost / quantity
            realized += size * (price - entry)
            cost -= size * entry
            quantity -= size
    assert result.daily.cash.iloc[-1] == pytest.approx(
        capital + realized - result.metrics['fees'] + result.metrics['funding'])


def constant(engine, candidate, risk=1.):
    return pd.DataFrame(dict(candidate=candidate, risk=risk), index=engine.close.index)


def test_signal_neutral_matches_actual_replay_and_switch_conserves_account(study):
    engine, start, end = study
    candidate = engine.spec['signal_candidates'][0]
    schedule = constant(engine, candidate)
    actual = engine.run('signal', schedule, start, end)
    weights = engine.targets[candidate]
    weights = pd.concat([weights.loc[weights.index < start].iloc[-1:], weights.loc[start:end-pd.Timedelta(hours=1)]])
    bars = {s: frame.loc[start-pd.Timedelta(hours=3):end-pd.Timedelta(hours=1)]
            for s, frame in engine.panel.bars.items()}
    execution = engine.spec['execution']
    expected = replay(bars, weights, engine.panel.funding, engine.rules, start,
        end-pd.Timedelta(hours=1), capital=1000., fee_rate=.001, slippage_bps=2.,
        participation=1., output_level='standard', liquidate_terminal=False)
    expected_daily = expected['daily'].copy()
    expected_daily.index = expected_daily.index.normalize()
    pd.testing.assert_frame_equal(actual.daily, expected_daily)
    assert actual.daily.index.equals(pd.date_range(start.normalize(), periods=3, freq='D'))
    assert len(actual.daily) == len(expected['daily'])
    assert len(actual.fills) > 0
    switched = schedule.copy()
    switch = start + pd.Timedelta(hours=24)
    switched.loc[switch:, 'candidate'] = engine.spec['signal_candidates'][1]
    switched.loc[switch:, 'risk'] = .5
    continuous = engine.run('signal', switched, start, end)
    pd.testing.assert_frame_equal(continuous.daily.loc[:start.normalize()], actual.daily.loc[:start.normalize()])
    assert continuous.daily.fees.is_monotonic_increasing
    assert continuous.metrics['terminal_equity'] == continuous.daily.equity.iloc[-1]
    # Futures wallet cash is initial cash plus closed PnL, less fees plus funding.
    assert continuous.daily.cash.iloc[-1] != execution['capital']
    assert continuous.metrics['fees'] == pytest.approx(continuous.fills.fee.sum())
    assert_wallet_conservation(actual)
    assert_wallet_conservation(continuous)


def test_grid_neutral_matches_core_and_schedule_handoff_keeps_history(study):
    engine, start, end = study
    neutral = engine.run('grid', constant(engine, 1.), start, end)
    assert len(neutral.fills) > 0 and neutral.metrics['funding_events'] > 0
    core_config = GridConfig(**neutral.metrics['grid_config'])
    core_rules = GridRules(**{key: Decimal(value) for key, value in neutral.metrics['grid_rules'].items()})
    frame = engine.panel.bars['BTCUSDT'].loc[start:end-pd.Timedelta(hours=1)]
    bars = [dict(id=f'BTCUSDT-{t.value}', time=t.isoformat(), price=float(row.close),
        close=float(row.close), high=float(row.high), low=float(row.low), volume=int(row.volume),
        completed_bar=True) for t, row in frame.iterrows()]
    _, core = run_experiment(None, bars=bars, config=core_config, rules=core_rules,
        capital=1000, fee_rate=.001, slippage=.0002, participation=1,
        market=Market.BINANCE_USDM, instrument_id='BTCUSDT', interval='1h',
        funding=engine.panel.funding['BTCUSDT'].rename(columns={'mark': 'mark_price'}),
        in_memory_store=True, return_artifacts=True)
    pd.testing.assert_frame_equal(neutral.fills, core['ledger'].rename(columns={'trade_notional': 'notional'}))
    assert neutral.metrics['terminal_equity'] == pytest.approx(core['daily'].equity.iloc[-1])
    assert neutral.metrics['funding'] == pytest.approx(core['daily'].funding.sum())
    switched_schedule = constant(engine, 1.)
    switch = start + pd.Timedelta(hours=24)
    switched_schedule.loc[switch:, 'candidate'] = .5
    switched = engine.run('grid', switched_schedule, start, end)
    assert len(switched.events) == len(frame)
    assert switched.events.time.is_unique
    pd.testing.assert_frame_equal(switched.fills.loc[switched.fills.execution_date < switch.isoformat()].reset_index(drop=True),
        neutral.fills.loc[neutral.fills.execution_date < switch.isoformat()].reset_index(drop=True))
    states = switched.events.set_index(pd.to_datetime(switched.events.time, utc=True)).state
    assert states.loc[switch].startswith('1.0/')
    assert states.loc[switch+pd.Timedelta(hours=1)].startswith('0.5/')
    assert switched.metrics['fees'] == pytest.approx(switched.fills.fee.sum())
    assert switched.metrics['terminal_equity'] == switched.daily.equity.iloc[-1]
    assert_wallet_conservation(neutral)
    assert_wallet_conservation(switched)


def test_journal_and_legacy_history_have_identical_accounts(study):
    engine, start, end = study
    schedule = constant(engine, 1.)
    schedule.loc[start + pd.Timedelta(hours=24):, 'risk'] = .5
    summary = engine.run('grid', schedule, start, end)
    engine.output_level = 'audit'
    actual = engine.run('grid', schedule, start, end)
    engine.research_event_journal = False
    expected = engine.run('grid', schedule, start, end)
    pd.testing.assert_frame_equal(summary.daily, actual.daily)
    pd.testing.assert_frame_equal(summary.fills, actual.fills)
    pd.testing.assert_frame_equal(summary.events, actual.events)
    assert summary.metrics == actual.metrics
    assert summary.audit is None
    pd.testing.assert_frame_equal(actual.audit['daily'], expected.audit['daily'])
    pd.testing.assert_frame_equal(actual.audit['funding_ledger'], expected.audit['funding_ledger'])
    assert actual.audit['result'] == expected.audit['result']
    assert actual.audit['order_events'] == expected.audit['order_events']
    pd.testing.assert_frame_equal(actual.daily, expected.daily)
    pd.testing.assert_frame_equal(actual.fills, expected.fills)
    pd.testing.assert_frame_equal(actual.events, expected.events)
    assert actual.metrics == expected.metrics


def test_spawn_workers_preserve_complete_account_results(study):
    from concurrent.futures import ProcessPoolExecutor
    from multiprocessing import get_context
    from factorlab.experiments.regime_optimization_study import _replay_account
    engine, start, end = study
    tasks = [(engine, 'grid', constant(engine, factor), start, end) for factor in (1., .5)]
    serial = list(map(_replay_account, tasks))
    with ProcessPoolExecutor(max_workers=2, mp_context=get_context('spawn')) as pool:
        parallel = list(pool.map(_replay_account, tasks))
    for expected, actual in zip(serial, parallel):
        pd.testing.assert_frame_equal(actual.daily, expected.daily)
        pd.testing.assert_frame_equal(actual.fills, expected.fills)
        pd.testing.assert_frame_equal(actual.events, expected.events)
        actual.metrics.pop('seconds')
        expected.metrics.pop('seconds')
        assert actual.metrics == expected.metrics


def test_parallel_validation_preserves_failed_candidates_and_selection(study, tmp_path, monkeypatch):
    import json
    import factorlab.experiments.regime_optimization_study as orchestration
    from factorlab.market.regime import fit_regime_classifier, RegimeSpecification
    from factorlab.research.regime_optimization import ResearchFold
    engine, start, end = study
    classifier = fit_regime_classifier(engine.close.BTCUSDT.loc[:start].iloc[:-1],
        RegimeSpecification(trend_window=24, volatility_window=8, minimum_fit_observations=100))
    fold = ResearchFold('diagnostic', engine.close.index[0], start, start, end,
                        end, end + pd.Timedelta(days=3))
    spec = engine.spec | dict(regime_asset='BTCUSDT', grid_entry_factors=[1., 'bad'],
        minimum_state_observations=24, high_volatility_risk_multipliers=[.5, 1.],
        data_version='fixture', overfitting={})

    def save_selection(selection, root, spec):
        orchestration.write(root / 'selection.json', dict(selected_id=selection.selected_id,
                                                          search=selection.search))
        selection.returns.to_csv(root / 'candidate_daily.csv')

    monkeypatch.setattr(orchestration, 'diagnose', save_selection)
    serial = orchestration.select_fold(engine, 'grid', fold, classifier, spec,
                                       tmp_path / 'serial', 'fixture', workers=1)
    parallel = orchestration.select_fold(engine, 'grid', fold, classifier, spec,
                                         tmp_path / 'parallel', 'fixture', workers=2)
    assert serial == parallel
    for family in ('fixed', 'trend', 'risk'):
        left = tmp_path / 'serial' / family
        right = tmp_path / 'parallel' / family
        assert json.loads((left / 'selection.json').read_text()) == json.loads(
            (right / 'selection.json').read_text())
        pd.testing.assert_frame_equal(pd.read_csv(left / 'candidate_daily.csv'),
                                      pd.read_csv(right / 'candidate_daily.csv'))
    fixed = json.loads((tmp_path / 'parallel/fixed/selection.json').read_text())
    assert fixed['search']['candidates'][1]['status'] == 'FAILED'


def test_zero_budget_grid_and_signal_are_cash_accounts(study):
    engine, start, end = study
    for kind, candidate in [('grid', 0.), ('signal', engine.spec['signal_candidates'][0])]:
        result = engine.run(kind, constant(engine, candidate, risk=0.), start, end)
        assert result.fills.empty
        assert result.daily.equity.eq(1000.).all()
        assert result.daily.cash.eq(1000.).all()
        assert result.metrics['fees'] == result.metrics['funding'] == 0
        assert result.metrics['net_return'] == result.metrics['max_drawdown'] == 0
