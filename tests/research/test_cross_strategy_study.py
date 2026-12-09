import numpy as np
import pandas as pd

from factorlab.research.cross_strategy.study import AllocationProtocol, replay_allocations, compare_allocations
from factorlab.research.cross_strategy.stress import JointStress, joint_bootstrap, transform_returns


def history():
    dates = pd.date_range('2020-01-01', periods=90, tz='UTC')
    rng = np.random.default_rng(19)
    frame = pd.DataFrame(rng.normal(.0003, .01, (90, 2)), index=dates, columns=['a', 'b'])
    return frame, pd.Series(dates+pd.Timedelta(hours=23), index=dates)


def test_causal_capital_and_cost_conservation():
    frame, releases = history()
    protocol = AllocationProtocol(methods=('equal', 'minimum_variance'), lookback=20,
                                  rebalance_every=10, bootstrap_paths=39)
    result = replay_allocations(frame, releases, protocol)
    equal = result['methods']['equal']
    assert equal['status'] == 'COMPLETED'
    first = equal['daily'][0]
    expected_cost = 10000*.95*.0005/(1+.95*.0005)
    assert np.isclose(first['cost'], expected_cost)
    assert np.isclose(first['equity'], (10000-expected_cost)*(1+.95*frame.iloc[20].mean()))
    changed = frame.copy()
    changed.iloc[40:] += .1
    rerun = replay_allocations(changed, releases, protocol)
    assert result['methods']['minimum_variance']['decisions'][:2] == rerun['methods']['minimum_variance']['decisions'][:2]
    assert all(all(d['constraint_checks'].values()) for d in equal['decisions'])


def test_hourly_period_reaches_optimizer_and_labels_legacy_records(monkeypatch):
    import factorlab.research.cross_strategy.study as study
    frame, releases = history()
    frame.index = pd.date_range('2020-01-01', periods=len(frame), freq='h', tz='UTC')
    releases = pd.Series(frame.index + pd.Timedelta(minutes=59), index=frame.index)
    optimizer = study.PortfolioOptimizer
    periods = []
    def capture(config):
        periods.append(config.return_period)
        return optimizer(config)
    monkeypatch.setattr(study, 'PortfolioOptimizer', capture)
    result = replay_allocations(frame, releases, AllocationProtocol(
        methods=('equal',), lookback=20, return_period='hourly', periods_per_year=8760))
    assert periods and set(periods) == {'hourly'}
    assert result['return_period'] == 'hourly'
    assert result['legacy_aliases']['daily'] == 'observation-period records'
    assert result['methods']['equal']['daily']


def test_missing_and_unavailable_history_preserve_methods():
    frame, releases = history()
    frame.iloc[3, 1] = np.nan
    protocol = AllocationProtocol(methods=('equal', 'minimum_variance'), lookback=20, bootstrap_paths=19)
    result = replay_allocations(frame, releases, protocol)
    assert set(result['methods']) == set(protocol.methods)
    assert all(v['status'] == 'DATA_LIMITED' for v in result['methods'].values())
    frame, releases = history()
    releases[:] = pd.Timestamp('2030-01-01', tz='UTC')
    result = replay_allocations(frame, releases, protocol)
    assert all(not v['daily'] for v in result['methods'].values())
    assert result['inference']['comparisons']['minimum_variance']['holm_p'] is None


def test_joint_paths_and_economic_stress():
    frame, _ = history()
    frame['b'] = frame.a*2
    paths, indices = joint_bootstrap(frame, steps=30, paths=13, mean_block_length=4)
    np.testing.assert_allclose(paths[:, :, 1], 2*paths[:, :, 0])
    assert paths.shape == (30, 13, 2)
    reversal = transform_returns(frame, JointStress('f', 'funding_reversal'), funding_pnl_returns=frame*.1)
    np.testing.assert_allclose(reversal['returns'], frame*.8)
    assert transform_returns(frame, JointStress('l', 'liquidity_execution'))['status'] == 'UNSUPPORTED'
    concentration = transform_returns(frame, JointStress('s', 'strategy_loss', .1, 'a'))['returns']
    assert concentration.iloc[-1].a == frame.iloc[-1].a-.1
    np.testing.assert_array_equal(concentration.b, frame.b)


def test_primary_centered_bootstrap_direction_and_fixed_family():
    rng = np.random.default_rng(217)
    baseline = rng.normal(0, .02, 200)
    outcomes = {}
    for method, values in [('equal', baseline), ('minimum_variance', baseline*.5), ('cvar', baseline*1.5)]:
        outcomes[method] = {'status': 'COMPLETED',
            'daily': [{'at': str(i), 'net_return': float(r)} for i, r in enumerate(values)]}
    protocol = AllocationProtocol(methods=('equal', 'minimum_variance', 'cvar'), bootstrap_paths=99)
    results = compare_allocations(outcomes, protocol)['comparisons']
    assert results['minimum_variance']['risk_reduction_p'] <= .02
    assert results['cvar']['risk_reduction_p'] >= .98
    assert results['minimum_variance']['holm_p'] <= .04
