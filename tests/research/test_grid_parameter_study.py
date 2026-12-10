"""Behavioral checks for parameter-study reductions and selection."""
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from factorlab.research.grid_simulation.scan import METRICS, paired, passive_paths, reduce_paths, summarize
from factorlab.experiments.grid_parameter_study import calibration_prefix, nondominated, stream_seed
from factorlab.research.grid_simulation import COLUMNS


def synthetic_base():
    from decimal import Decimal
    from factorlab.research.grid_simulation import BatchGridConfig
    from tests.research.test_mc_grid_tail_convergence import settings
    definition, config, rules = settings()
    return BatchGridConfig(config, rules, capital=Decimal(str(definition['capital'])),
        fee_rate=Decimal(definition['costs']['fee_rate']),
        slippage=Decimal(definition['costs']['slippage']), capacity=Decimal(definition['capacity']))


def test_trace_reduction_uses_executed_fill_units_and_initial_observation():
    trace = np.zeros((1, 3, len(COLUMNS)))
    for name, values in {'equity': [1000, 1001, 1002], 'inventory': [0, .1, .2],
                         'committed': [100, 200, 300], 'fills': [0, 1, 2],
                         'maximum_drawdown': [0, .01, .02]}.items():
        trace[0, :, COLUMNS.index(name)] = values
    fills = [np.array([[1, 1, 0, 2, .1, 100, .004, .006],
                       [2, 2, 0, 1, .1, 90, .0036, .0054]])]
    result = SimpleNamespace(trace=trace, fills=fills)
    values = reduce_paths(result, np.array([[110, 100, 90]]), SimpleNamespace(capital=1000))
    row = dict(zip(METRICS, values[0]))
    assert row['turnover'] == pytest.approx(19)
    assert row['mean_committed'] == 200
    assert row['mean_exposure'] == pytest.approx(28 / 3)
    assert row['maximum_exposure'] == 18
    assert row['net_return'] == pytest.approx(.002)


def test_fractional_cvar_and_unconditional_no_fill_population():
    values = np.zeros((10, len(METRICS)))
    values[:, 0] = -np.arange(10) / 100
    summary = summarize(values)
    assert summary['cvar95'] == pytest.approx(.09)
    assert summary['loss_probability'] == .9
    assert summary['fill_probability'] == 0
    assert summary['profit_per_mean_committed'] is None


def test_pareto_dominance_preserves_equal_and_tradeoff_rows():
    assert nondominated([[0, 2], [1, 1], [2, 2], [0, 2]]) == [0, 1, 3]
    with pytest.raises(ValueError):
        nondominated([[float('nan'), 1]])


def test_paired_results_are_not_unpaired_errors():
    baseline = np.ones((4, len(METRICS))) * np.arange(4)[:, None]
    comparison = paired(baseline + .25, baseline)
    assert comparison['net_return']['mean_difference'] == .25
    assert comparison['net_return']['path_standard_error'] == 0
    with pytest.raises(ValueError):
        paired(baseline, baseline[:2])


def test_calibration_prefix_does_not_fit_validation_returns():
    from factorlab.research.monte_carlo import MonteCarloInput
    timestamps = np.array(['2026-07-14T22', '2026-07-14T23', '2026-07-15T00',
                           '2026-07-15T01'], dtype='datetime64[h]')
    returns = np.array([[.01], [-.02], [.03], [.9]])
    inputs = MonteCarloInput(weights=[1.], historical_returns=returns,
        timestamps=timestamps, available_at=timestamps, assets=('asset',), initial_prices=[100.])
    prefix, receipt = calibration_prefix(inputs, {'source': 'test'}, '2026-07-15T00:00:00Z')
    np.testing.assert_array_equal(prefix.historical_returns, returns[:3])
    expected = np.log1p(returns[:3])
    assert prefix.volatility[0] == pytest.approx(expected.std(ddof=1))
    assert prefix.drift[0] == pytest.approx(expected.mean() + .5 * expected.var(ddof=1))
    assert receipt['returns'] == 3


def test_stage_model_replicate_seed_intervals_do_not_overlap():
    settings = dict(models=['gbm', 'moving_block_bootstrap', 'regime_historical', 'jump_down'],
        random_domains=dict(A=100000000, B=500000000, C=1000000000, D=2000000000),
        model_stride=10000000, replicate_stride=1000000, batch_size=128,
        **{stage: dict(paths=100000) for stage in 'ABCD'})
    seeds = [stream_seed(settings, stage, model, replicate)
             for stage in 'ABCD' for model in settings['models'] for replicate in range(5)]
    assert len(set(seeds)) == len(seeds)
    assert min(np.diff(sorted(seeds))) >= settings['replicate_stride']
    assert max(seeds) + 100000 < 2**32


def test_trace_without_fill_collection_preserves_economics():
    from factorlab.research.grid_simulation import simulate
    base = synthetic_base()
    prices = np.array([[200., 180., 190., 180., 200.]])
    full = simulate(prices, base, backend='cpu', trace=True)
    compact = simulate(prices, base, backend='cpu', trace=True, collect_fills=False)
    assert compact.fills is None
    np.testing.assert_array_equal(compact.trace, full.trace)
    np.testing.assert_allclose(reduce_paths(compact, prices, base), reduce_paths(full, prices, base))


@pytest.mark.parametrize('level', ['summary'])
def test_output_levels_reuse_exact_scan_artifacts(tmp_path, monkeypatch, level):
    from factorlab.research.grid_simulation import scan as study
    values = np.arange(48, dtype=float).reshape(4, 12) / 100
    monkeypatch.setattr(study, 'evaluate_prices',
        lambda prices, config, **kwargs: (values.copy(), values / 2, values / 3))
    reports = []
    for name, requested in [('legacy', None), ('explicit', level)]:
        directory = tmp_path / name
        directory.mkdir()
        reports.append(study.run_scan(directory, configs=[('baseline', None)],
            price_batches=[(0, np.ones((4, 2)))], paths=4, batch_size=4,
            output_level=requested))
    policy = reports[1].pop('output_policy')
    assert policy['level'] == level
    assert policy['complete_audit'] is False
    assert policy['omitted_evidence'] == ['observation_traces', 'fills', 'events']
    assert reports[0] == reports[1]
    assert {p.name for p in (tmp_path / 'explicit').iterdir()} == {
        'cash.npy', 'baseline.npy', 'baseline-hold.npy', 'baseline-endowed.npy'}
    for path in (tmp_path / 'legacy').iterdir():
        assert path.read_bytes() == (tmp_path / 'explicit' / path.name).read_bytes()


@pytest.mark.parametrize('level', ['', 'compact', True, 1, []])
def test_invalid_output_level_fails_before_scan_materialization(tmp_path, level):
    from factorlab.research.grid_simulation.scan import run_scan
    with pytest.raises(ValueError, match='output_level'):
        run_scan(tmp_path, configs=[('baseline', None)], price_batches=[],
                 paths=4, batch_size=4, output_level=level)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize('level', ['standard', 'full'])
def test_unavailable_grid_output_levels_fail_before_materialization(tmp_path, level):
    from factorlab.research.grid_simulation.scan import run_scan
    with pytest.raises(ValueError, match='existing grid scan supports summary only'):
        run_scan(tmp_path, configs=[('baseline', None)], price_batches=[],
                 paths=4, batch_size=4, output_level=level)
    assert not list(tmp_path.iterdir())


def test_fixed_limit_control_matches_existing_r06_execution():
    from tests.research.grid_control_fixture import simulate, stats
    base = synthetic_base()
    prices = np.array([[200., 210., 200., 220., 180.]])
    bars = [{'time': f'2026-11-15T0{i}:00:00Z', 'close': price, 'volume': 10}
            for i, price in enumerate(prices[0])]
    nav, fills = simulate(bars, quantity='.1')
    expected = stats(nav, fills)
    row = dict(zip(METRICS, passive_paths(prices, base)[0]))
    for key, old in [('net_return', 'net_return'), ('maximum_drawdown', 'max_drawdown'),
                     ('fills', 'fills'), ('turnover', 'turnover_usdt'), ('fees', 'fees'),
                     ('slippage', 'slippage'), ('maximum_committed', 'max_committed')]:
        assert row[key] == pytest.approx(expected[old])
    assert row['fills'] == 1
    assert row['terminal_inventory'] == .1
