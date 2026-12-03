from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
import multiprocessing
from dataclasses import replace
from itertools import permutations

import numpy as np
import pandas as pd
import pytest

from factorlab.research.external_validation.replay import MarketPanel
from factorlab.research.permutation import (
    empirical_report, permute_market, resample_returns, return_risk_report,
)


def panel():
    index = pd.date_range('2020-01-01', periods=14)
    close = pd.DataFrame(np.cumprod(1 + np.arange(28).reshape(14, 2) / 500, axis=0) * 100,
                         index=index, columns=['a', 'b'])
    opening = close * .99
    volume = pd.DataFrame(np.arange(28).reshape(14, 2) + 100., index=index, columns=close.columns)
    return MarketPanel(('a', 'b'), close, opening, close * 1.02, opening * .98, volume,
                       close.a.rename('benchmark'), '', '')


@pytest.mark.parametrize('variant', ['joint_bar', 'independent_template'])
def test_market_invariants(variant):
    market = panel()
    out = permute_market(market, seed=42, path_id=3, variant=variant, start='2020-01-03', end='2020-01-12')
    assert len(out.close) == 12
    pd.testing.assert_frame_equal(out.close.iloc[:3], market.close.iloc[:3])
    for field in ('close', 'opening', 'high', 'low'):
        assert np.isfinite(getattr(out, field)).all().all()
        assert (getattr(out, field) > 0).all().all()
    assert (out.high >= out.close).all().all()
    assert (out.high >= out.opening).all().all()
    assert (out.low <= out.close).all().all()
    assert (out.low <= out.opening).all().all()
    np.testing.assert_allclose(out.close.iloc[-1], market.close.iloc[11])
    np.testing.assert_allclose(out.benchmark_close, out.close.a)
    source = ((out.volume.a.iloc[3:].to_numpy() - 100) / 2).astype(int)
    np.testing.assert_array_equal(out.volume.b.iloc[3:], market.volume.b.iloc[source])
    np.testing.assert_array_equal(np.sort(source), np.arange(3, 12))
    if variant == 'joint_bar':
        np.testing.assert_allclose(out.opening.a.iloc[3:].to_numpy() / out.close.a.iloc[2:-1],
                                   market.opening.a.iloc[source].to_numpy() / market.close.a.iloc[source-1])
    else:
        assert not np.allclose(out.close.a.pct_change().iloc[3:], market.close.a.pct_change().iloc[source])
    np.testing.assert_allclose(out.high.a.iloc[3:].to_numpy() / out.close.a.iloc[3:],
                               market.high.a.iloc[source].to_numpy() / market.close.a.iloc[source])


@pytest.mark.parametrize('variant', ['joint_bar', 'independent_template'])
def test_masks_segment_anchors_and_future(variant):
    market = panel()
    for name in ('close', 'opening', 'high', 'low', 'volume'):
        getattr(market, name).iloc[5:7, 1] = np.nan
    out = permute_market(market, seed=7, path_id=9, variant=variant, start='2020-01-02', end='2020-01-12')
    pd.testing.assert_frame_equal(out.close.isna(), market.close.iloc[:12].isna())
    np.testing.assert_allclose(out.close.iloc[[1, 5, 7]], market.close.iloc[[1, 5, 7]], equal_nan=True)
    changed = replace(market, **{name: getattr(market, name).copy() for name in ('close', 'opening', 'high', 'low', 'volume')})
    for name in ('close', 'opening', 'high', 'low', 'volume'):
        getattr(changed, name).iloc[12:] = -np.inf
    again = permute_market(changed, seed=7, path_id=9, variant=variant, start='2020-01-02', end='2020-01-12')
    pd.testing.assert_frame_equal(out.close, again.close)


@pytest.mark.parametrize('variant', ['joint_bar', 'independent_template'])
def test_identity_order_reconstruction(monkeypatch, variant):
    import factorlab.research.permutation as module

    class Identity:
        def permutation(self, rows):
            return rows.copy()

    monkeypatch.setattr(module, '_rng', lambda seed, path_id: Identity())
    market = panel()
    out = permute_market(market, seed=0, path_id=0, variant=variant,
                         start='2020-01-01', end='2020-01-14')
    for name in ('close', 'opening', 'high', 'low', 'volume'):
        np.testing.assert_allclose(getattr(out, name), getattr(market, name), rtol=2e-14)
    np.testing.assert_allclose(out.benchmark_close, market.benchmark_close, rtol=2e-14)


def test_validation():
    market = panel()
    market.high.iloc[4, 0] = 1
    with pytest.raises(ValueError, match='ordering'):
        permute_market(market, seed=0, path_id=0, variant='joint_bar', start='2020-01-01', end='2020-01-14')
    market = panel()
    market.volume.iloc[4, 0] = np.nan
    with pytest.raises(ValueError, match='masks'):
        permute_market(market, seed=0, path_id=0, variant='joint_bar', start='2020-01-01', end='2020-01-14')
    for bad in (0., -1., np.inf):
        market = panel()
        market.close.iloc[2, 0] = bad
        with pytest.raises(ValueError):
            permute_market(market, seed=0, path_id=0, variant='joint_bar', start='2020-01-01', end='2020-01-14')


def test_absolute_identity_parallel_and_global_rng():
    def draw(i):
        return permute_market(panel(), seed=13, path_id=i, variant='independent_template', start='2020-01-01', end='2020-01-14').close
    state = np.random.get_state()
    serial = {i: draw(i) for i in range(5)}
    with ThreadPoolExecutor(3) as executor:
        parallel = list(executor.map(draw, [4, 2, 0, 3, 1]))
    for i, result in zip([4, 2, 0, 3, 1], parallel):
        pd.testing.assert_frame_equal(result, serial[i])
    after = np.random.get_state()
    np.testing.assert_array_equal(state[1], after[1])
    assert state[2:] == after[2:]


def test_exhaustive_ties_and_failure_bounds():
    values = [1., 1., 2.]
    paths = [dict(path_id=i, status='completed', statistics={'score': p[0], 'other': -p[0]})
             for i, p in enumerate(permutations(values))]
    report = empirical_report({'score': 2., 'other': -2.}, paths, seed=3, null_hypothesis='exchangeable', requested_paths=6)
    assert report['statistics']['score']['p_value'] == 3/7
    assert report['statistics']['other']['p_value'] == 1.
    assert report['statistics']['score']['holm_p_value'] == 6/7
    paths[-1] = dict(path_id=5, status='failed', error='replay failed')
    report = empirical_report({'score': 2., 'other': -2.}, paths, seed=3, null_hypothesis='exchangeable', requested_paths=7)
    score = report['statistics']['score']
    assert report['status'] == 'incomplete'
    assert report['failed_paths'] == report['missing_paths'] == 1
    assert score['p_value'] == 2/6
    assert score['requested_p_bounds'] == {'lower': 2/8, 'upper': 4/8}
    empty = empirical_report({'x': 1.}, [], seed=0, null_hypothesis='null', requested_paths=3)
    assert empty['statistics']['x']['p_value'] is None
    assert empty['statistics']['x']['requested_p_bounds'] == {'lower': .25, 'upper': 1.}
    with pytest.raises(ValueError, match='complete finite'):
        empirical_report({'x': 1.}, [dict(path_id=0, status='completed', statistics={})], seed=0, null_hypothesis='null', requested_paths=1)


@pytest.mark.parametrize('method', ['permutation', 'iid', 'mbb', 'stationary'])
def test_return_resampling_shared_indices(method):
    values = np.column_stack((np.arange(10)/100, np.arange(10)/200))
    out = resample_returns(values, seed=2, path_id=8, method=method, block_length=3)
    np.testing.assert_array_equal(out[:, 0], out[:, 1]*2)
    if method == 'permutation':
        np.testing.assert_allclose(np.prod(1 + out, axis=0), np.prod(1 + values, axis=0))
        np.testing.assert_array_equal(np.sort(out[:, 0]), values[:, 0])
    if method == 'mbb':
        for start in (0, 3, 6):
            np.testing.assert_allclose(np.diff(out[start:start+3, 0]), .01)
    if method == 'stationary':
        from factorlab.research.monte_carlo.resampling import stationary_indices
        ids = stationary_indices(10, 10, 1, seed=2, first_path=8, mean_block_length=3)[:, 0]
        np.testing.assert_array_equal(out, values[ids])


def _process_market_draw(path_id):
    return permute_market(panel(), seed=13, path_id=path_id,
                          variant='independent_template', start='2020-01-01',
                          end='2020-01-14').close


def test_process_shards_absolute_identity():
    ids = [7, 2, 11, 0]
    expected = {i: _process_market_draw(i) for i in ids}
    with ProcessPoolExecutor(2, mp_context=multiprocessing.get_context('spawn')) as pool:
        first = list(pool.map(_process_market_draw, ids[:2]))
        second = list(pool.map(_process_market_draw, ids[2:]))
    for i, actual in zip(ids, first + second):
        pd.testing.assert_frame_equal(actual, expected[i])


def test_numerical_ties_for_invariant_product():
    returns = np.array([.2, -.13, .007, -.011, .3, -.21, .09])
    observed = float(np.prod(1 + returns) - 1)
    paths = [dict(path_id=i, status='completed', statistics={
        'profit': float(np.prod(1 + resample_returns(
            returns, seed=91, path_id=i, method='permutation')) - 1)})
        for i in range(32)]
    # Include an explicitly lower last-bit evaluation of the same invariant.
    paths[0]['statistics']['profit'] = float(np.nextafter(observed, -np.inf))
    report = empirical_report({'profit': observed}, paths, seed=91,
                              null_hypothesis='fixed_return_multiset', requested_paths=32)
    assert report['statistics']['profit']['p_value'] == 1.
    assert report['tie_tolerance']['rtol'] == 1e-12
    assert report['tie_tolerance']['atol'] == 1e-14
    paths[0]['statistics']['profit'] = observed - 1e-8
    separated = empirical_report({'profit': observed}, paths, seed=91,
                                 null_hypothesis='fixed_return_multiset', requested_paths=32)
    assert separated['statistics']['profit']['exceedances'] == 31


def test_exhaustive_no_signal_and_planted_temporal_signal():
    # A frozen lag-sign rule earns the maximum on a persistent planted series.
    # The no-signal control holds zero exposure, regardless of return ordering.
    returns = np.array([-.04, -.03, -.02, .02, .03, .04])

    def statistics(values):
        values = np.asarray(values)
        return {'no_signal': float(np.dot(np.zeros(len(values)-1), values[1:])),
                'planted': float(np.dot(np.sign(values[:-1]), values[1:]))}

    observed = statistics(returns)
    paths = [dict(path_id=i, status='completed', statistics=statistics(values))
             for i, values in enumerate(permutations(returns))]
    report = empirical_report(observed, paths, seed=0,
                              null_hypothesis='exchangeable_time_order', requested_paths=len(paths))
    assert report['statistics']['no_signal']['p_value'] == 1.
    planted = report['statistics']['planted']
    assert planted['p_value'] < .1
    assert planted['p_value'] == pytest.approx((1 + sum(
        p['statistics']['planted'] > observed['planted'] or np.isclose(
            p['statistics']['planted'], observed['planted'], rtol=1e-12, atol=1e-14)
        for p in paths)) / (len(paths) + 1))


def test_iid_zero_drift_nonzero_causal_rule_size_and_planted_control():
    # Predeclared diagnostic: 80 experiments, 99 paths, alpha=.05;
    # size <= .15 and mean p in [.35,.65] are deliberately broad, not certification.
    rng = np.random.default_rng(81239)
    null_p, planted_p = [], []

    def score(returns):
        return float(np.dot(np.sign(returns[:-1]), returns[1:]))

    for experiment in range(80):
        innovations = rng.normal(0., .01, 80)
        planted = innovations.copy()
        for t in range(1, len(planted)):
            planted[t] += .85 * planted[t-1]
        for values, results in ((innovations, null_p), (planted, planted_p)):
            # Lag-sign exposures are frozen and causal, and nonzero almost surely.
            observed = score(values)
            paths = [dict(path_id=i, status='completed', statistics={
                'lag_sign': score(resample_returns(values, seed=experiment,
                                                   path_id=i, method='permutation'))})
                for i in range(99)]
            report = empirical_report({'lag_sign': observed}, paths, seed=experiment,
                                      null_hypothesis='iid_zero_drift', requested_paths=99)
            results.append(report['statistics']['lag_sign']['p_value'])
    assert np.mean(np.asarray(null_p) <= .05) <= .15
    assert .35 <= np.mean(null_p) <= .65
    assert np.mean(np.asarray(planted_p) <= .05) >= .8
    assert np.median(planted_p) < np.median(null_p)


def test_total_loss_is_absorbing_wealth():
    report = return_risk_report([.2, -1., -.1, .3], seed=4,
                                path_ids=[0, 1], method='permutation')
    for path in report['paths']:
        nav = np.asarray(path['nav'])
        first_zero = np.flatnonzero(nav == 0)[0]
        np.testing.assert_array_equal(nav[first_zero:], 0.)
        assert path['terminal_nav'] == 0.
        assert path['maximum_drawdown'] == 1.
        assert path['longest_losing_streak'] in (1, 2)
    assert report['statistics']['loss_probability']['estimate'] == 1.
    assert report['statistics']['tails']['0.95']['cvar'] == pytest.approx(1.)
    with pytest.raises(ValueError, match='at least -1'):
        resample_returns([-1.01], seed=0, path_id=0, method='iid')


def test_risk_nav_drawdown_streak():
    report = return_risk_report([-.1, -.2, .3, -.1], seed=4, path_ids=[0, 3], method='permutation')
    for p in report['paths']:
        nav = np.array(p['nav'])
        assert nav[0] == 1
        assert nav[-1] == pytest.approx(.9*.8*1.3*.9)
        assert p['maximum_drawdown'] == pytest.approx(np.max(1-nav/np.maximum.accumulate(nav)))
        assert 1 <= p['longest_losing_streak'] <= 3
    assert report['profitability_significance'] is False
