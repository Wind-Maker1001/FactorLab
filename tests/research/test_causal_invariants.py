"""Generated causal controls and deliberately leaking sensitivity controls."""
from copy import deepcopy

import numpy as np
import pandas as pd
import pytest

from factorlab.compute import operators
from factorlab.compute.rolling import rolling
from factorlab.factors.preprocess import preprocess_wide
from factorlab.market.regime import build_market_regime_features
from factorlab.models.ridge import RidgeResearchModel
from factorlab.research.cross_sectional_factors import definitions, factors
from factorlab.research.feature_cache import FeatureCache
from tests.research.causal_invariants import assert_causal, assert_history_equal, future_variants
from tests.research.test_research_feature_cache import CONTEXT, panel


@pytest.fixture
def prices():
    rng = np.random.default_rng(1902)
    return pd.DataFrame(100 * np.exp(rng.normal(0, .01, (160, 4)).cumsum(axis=0)),
                        index=pd.date_range('2024-01-01', periods=160, freq='D'),
                        columns=list('ABCD'))


@pytest.mark.parametrize('stop', [65, 100, 130])
@pytest.mark.parametrize('operation', ['returns', 'volatility', 'mean', 'min', 'max', 'breakout'])
def test_public_operators(prices, stop, operation):
    def compute(x):
        if operation == 'returns':
            return operators.returns(x)
        if operation == 'volatility':
            return operators.volatility(x, 20)
        return operators.market_feature(x, operation, 20)
    cutoff = prices.index[stop]
    for _, changed in future_variants(prices, cutoff):
        assert_history_equal(compute(prices), compute(changed), cutoff)
    assert_history_equal(compute(prices.iloc[:stop+1]), compute(prices), cutoff)


@pytest.mark.parametrize('backend', ['pandas-reference', 'pandas-compiled-rolling'])
@pytest.mark.parametrize('operation', ['mean', 'sum', 'min', 'max'])
@pytest.mark.parametrize('dimensions', [1, 2])
def test_array_rolling(prices, backend, operation, dimensions):
    values = prices.to_numpy() if dimensions == 2 else prices.A.to_numpy()
    changed = values.copy()
    changed[101:] = np.nan
    compute = lambda x: rolling(x, 20, operation, backend=backend)
    assert_history_equal(compute(values), compute(changed), 100, times=np.arange(len(values)))
    np.testing.assert_allclose(compute(values), rolling(values, 20, operation,
                               backend='pandas-reference'), equal_nan=True)


@pytest.mark.parametrize('stop', [65, 90, 120])
def test_daily_factor_registry_generated_panel(stop):
    from factorlab.factors.registry import compute_factors
    from tests.research.test_factors_phase1 import FACTOR_NAMES, _bars
    data = _bars(150, ('600000.SH', '000001.SZ'))
    rng = np.random.default_rng(1902)
    data['adj_close'] *= np.exp(rng.normal(0, .02, len(data)))
    cutoff = sorted(data.date.unique())[stop]
    def compute(x):
        return compute_factors(x, FACTOR_NAMES).set_index('date').sort_index()
    expected = compute(data)
    changed = data.copy()
    columns = ['adj_close', 'volume', 'amount', 'turnover']
    changed.loc[changed.date > cutoff, columns] *= 100
    assert_history_equal(expected, compute(changed), cutoff)
    assert_history_equal(expected, compute(data.loc[data.date <= cutoff]), cutoff)


@pytest.mark.parametrize('method', ['rank', 'zscore'])
def test_contemporaneous_cross_section(prices, method):
    compute = lambda x: preprocess_wide(x, method=method, lower_quantile=.01, upper_quantile=.99)
    for _, changed in future_variants(prices, prices.index[100]):
        assert_history_equal(compute(prices), compute(changed), prices.index[100])
    changed = prices.copy()
    changed.loc[prices.index[100], 'D'] = 1e6
    assert not compute(prices).loc[prices.index[100]].equals(compute(changed).loc[prices.index[100]])


@pytest.mark.parametrize('method', ['notional_neutral', 'beta_neutral', 'risk_budget'])
def test_neutral_targets_future_listing_and_delisting(prices, method):
    from factorlab.portfolio.construction import construct_targets
    scores = prices.pct_change(fill_method=None)
    # E exists in the aligned panel but is not listed until after the decision.
    scores['E'] = np.nan
    scores.loc[scores.index[110]:, 'E'] = .1
    cutoff = scores.index[100]
    def compute(x):
        return construct_targets(x, x * 0 + .2, x * 0 + 1,
                                 method=method, k=2)
    changed = scores.copy()
    changed.loc[changed.index > cutoff, 'A'] = np.nan
    changed.loc[changed.index > cutoff, 'E'] = -.2
    assert_history_equal(compute(scores), compute(changed), cutoff)
    assert_history_equal(compute(scores.loc[:cutoff]), compute(scores), cutoff)


def test_market_state(prices):
    def compute(x):
        return build_market_regime_features(x.A.rename('close').rename_axis('date').reset_index()).set_index('date')
    for _, changed in future_variants(prices, prices.index[100]):
        assert_history_equal(compute(prices), compute(changed), prices.index[100])


def test_frozen_ridge_predictions(prices):
    model = RidgeResearchModel().fit(prices.iloc[:50], prices.A.iloc[:50].shift(-1).fillna(100))
    frozen = deepcopy(model)
    for _, changed in future_variants(prices, prices.index[100]):
        assert_history_equal(deepcopy(frozen).predict(prices), deepcopy(frozen).predict(changed), prices.index[100])
    np.testing.assert_array_equal(model.scaler_.mean_, frozen.scaler_.mean_)


@pytest.mark.parametrize('stop', [1500, 1800])
@pytest.mark.parametrize('mode', ['truncate', 'replace', 'missing', 'universe'])
def test_panel_factors_and_cache(tmp_path, stop, mode):
    original = panel(2100)
    eligible = original.field('close').notna()
    changed = deepcopy(original)
    cutoff = eligible.index[stop]
    changed_eligible = eligible.copy()
    for symbol, bars in changed.bars.items():
        if mode == 'truncate':
            changed.bars[symbol] = bars.loc[:cutoff].copy()
        elif mode in ('replace', 'missing'):
            bars.loc[bars.index > cutoff] = 1e7 if mode == 'replace' else np.nan
        else:
            changed_eligible.loc[eligible.index > cutoff, symbol] = False
        events = changed.funding[symbol]
        events.loc[events.timestamp > cutoff, 'rate'] = .9
    if mode == 'truncate':
        changed_eligible = changed_eligible.loc[:cutoff]
    cache = FeatureCache(tmp_path, dataset_version='full', context=CONTEXT)
    expected = factors(original, eligible, definitions(), cache=cache)
    actual = factors(changed, changed_eligible, definitions(),
                     cache=FeatureCache(tmp_path, dataset_version=mode, context=CONTEXT))
    assert_history_equal(expected, actual, cutoff)
    assert_history_equal(factors(changed, changed_eligible, definitions()), actual, cutoff)


@pytest.mark.parametrize('leak', ['future_return', 'centered', 'standardize', 'detector_fit',
                                 'future_universe', 'cache', 'funding'])
@pytest.mark.parametrize('stop', [65, 100, 130])
def test_deliberate_leaks_are_detected(prices, leak, stop):
    cutoff = prices.index[stop]
    def compute(x):
        if leak == 'future_return':
            return x.pct_change(fill_method=None).shift(-1)
        if leak == 'centered':
            return x.rolling(9, center=True).mean()
        if leak == 'standardize':
            return (x - x.mean()) / x.std()
        if leak == 'detector_fit':
            return x.gt(x.mean()).astype(float)
        if leak == 'future_universe':
            return x.rank(axis=1).mul((x.iloc[-1] < 200).astype(float), axis=1)
        if leak == 'cache':
            # A deliberately broken cache fills every historical key with the
            # latest observation, rather than the key's available observation.
            return x * 0 + x.iloc[-1]
        return x.shift(-1).rolling(8).sum()
    def perturb(x, boundary):
        x.loc[x.index > boundary] = 1e6
        return x
    with pytest.raises(AssertionError):
        assert_causal(compute, prices, cutoff, perturb)
    assert_causal(lambda x: x.rolling(8).mean(), prices, cutoff, perturb)


@pytest.mark.parametrize('stop', [600, 800])
def test_strategy_signals_append_and_future_funding(stop):
    from factorlab.research.multi_mechanism_signals import candidates, target_weights_batch
    p = panel(1000)
    close = p.field('close')
    funding = close * 0 - .001
    cutoff = close.index[stop]
    expected = target_weights_batch(close, candidates(), funding)
    assert_history_equal(expected, target_weights_batch(close.loc[:cutoff], candidates(),
                         funding.loc[:cutoff]), cutoff)
    changed, changed_funding = close.copy(), funding.copy()
    changed.loc[changed.index > cutoff] *= 10
    changed_funding.loc[changed.index > cutoff] = .5
    assert_history_equal(expected, target_weights_batch(changed, candidates(), changed_funding), cutoff)


def test_walk_forward_future_training_selection():
    from tests.research.test_walk_forward_factor_selection import panel as wfo_panel, runner
    dates, data = wfo_panel()
    baseline = runner().run(data, calendar=dates)
    cutoff = pd.Timestamp('2020-03-15')
    changed = data.copy()
    future = changed.date > cutoff
    changed.loc[future, ['REV1', 'MOM20', 'EXCESS_RET5']] *= -19
    actual = runner().run(changed, calendar=dates)
    before = baseline.predictions.set_index('date').sort_index()
    after = actual.predictions.set_index('date').sort_index()
    assert len(before.loc[:cutoff]) > 0
    assert_history_equal(before, after, cutoff)
    assert baseline.factor_selection.iloc[0].selection_hash == actual.factor_selection.iloc[0].selection_hash


@pytest.mark.parametrize('account_backend', ['python', 'native'])
def test_python_zig_strategy_history(account_backend):
    if account_backend == 'native':
        pytest.importorskip('ziglang')
    from factorlab.research.external_validation.monte_carlo import _simulate_paired_path_strategies
    rng = np.random.default_rng(1902)
    close = 100 * np.exp(rng.normal(.0005, .01, (360, 8)).cumsum(axis=0))
    sp = close[:, 0].copy()
    changed = close.copy()
    changed[321:] *= 10
    traces = []
    for values in (close, changed):
        trace = {}
        _simulate_paired_path_strategies(values, values * .999, np.full_like(values, 1e7), sp,
                                         warmup_days=252, omit_sndk=False,
                                         account_backend=account_backend, trace=trace)
        traces.append(trace)
    assert traces[0]
    for version in traces[0]:
        # Account traces begin at warmup, not at observation zero.
        assert_history_equal(traces[0][version], traces[1][version], 320,
                             times=np.arange(252, 360))


@pytest.mark.parametrize('shape', ['series', 'frame', 'array'])
def test_comparator_rejects_missing_or_changed_history(prices, shape):
    original = prices.A if shape == 'series' else prices
    times = prices.index
    if shape == 'array':
        original = original.to_numpy()
    changed = original.copy()
    if shape == 'array':
        changed[20] += 1
    else:
        changed.iloc[20] += 1
    with pytest.raises(AssertionError):
        assert_history_equal(original, changed, times[100], times=times)
    with pytest.raises(AssertionError):
        assert_history_equal(original, original[:90], times[100], times=times)
    assert_history_equal(original, original[:101], times[100], times=times)


def test_settlement_at_next_open_is_not_known():
    from factorlab.research.cross_sectional_data import ResearchPanel, settled_funding
    index = pd.date_range('2024-01-01', periods=20, freq='h', tz='UTC')
    events = pd.DataFrame({'timestamp': index, 'rate': np.arange(20, dtype=float), 'mark': 100.})
    original = ResearchPanel({}, {'A': events}, {}, [])
    changed = deepcopy(original)
    changed.funding['A'].loc[11:, 'rate'] = 1e9
    before = dict(zip(('known', 'cumulative'), settled_funding(original, index)))
    after = dict(zip(('known', 'cumulative'), settled_funding(changed, index)))
    assert_history_equal(before, after, index[10])
    assert before['known'].loc[index[10], 'A'] == 10


def test_availability_not_observation_time(prices):
    events = prices.A.iloc[:12].copy()
    available = events.index + pd.Timedelta(days=5)
    cutoff = events.index[8]
    def known(x):
        return x.set_axis(x.index + pd.Timedelta(days=5)).reindex(prices.index).ffill()
    for _, changed in future_variants(events, cutoff, available_at=available):
        assert_history_equal(known(events), known(changed), cutoff)
    changed = events.copy()
    changed.loc[available > cutoff] = 1e9
    with pytest.raises(AssertionError):
        assert_history_equal(events, changed, cutoff)
