import numpy as np
import pandas as pd
import pytest

from factorlab.strategies import target_math as math
from factorlab.strategies.v69_native import TICKERS


def test_cap_preserves_caller_nan_reduction_and_intermediate_limit():
    weights = np.array([.3, .2, np.nan])
    array_result = math.cap(weights, math.V100_LIMIT, gross=weights.sum())
    series = pd.Series(weights)
    pandas_result = math.cap(series, math.V100_LIMIT, gross=series.sum())
    np.testing.assert_array_equal(array_result, weights)
    pd.testing.assert_series_equal(pandas_result, series * (math.V100_LIMIT / .5))
    stages = np.array([.4, .2])
    first = math.cap(stages, math.V100_LIMIT, gross=stages.sum())
    expected = first * math.EXPOSURE_SCALE
    np.testing.assert_array_equal(
        math.cap(expected, math.GROSS_LIMIT, gross=expected.sum()),
        expected * (math.GROSS_LIMIT / expected.sum()))


@pytest.mark.parametrize('direction', [-1, 0, 1])
def test_band_account_state_and_entry_threshold(direction):
    fast = np.full(8, 100.)
    vol = np.full(8, .02)
    threshold = 100. * (1 + .5 * .02)
    price = threshold if direction == 0 else np.nextafter(threshold, np.inf if direction > 0 else -np.inf)
    prices = np.full(8, price)
    target = np.full(8, .04)
    valid = np.ones(8, dtype=bool)
    empty = np.zeros(8)
    held = np.ones(8)
    fresh = math.band(prices, valid, empty, fast, vol, 90., .5, target)
    continuing = math.band(prices, valid, held, fast, vol, 90., .5, target)
    np.testing.assert_array_equal(fresh, target if direction > 0 else empty)
    np.testing.assert_array_equal(continuing, target)
    np.testing.assert_array_equal(empty, np.zeros(8))
    np.testing.assert_array_equal(held, np.ones(8))


def test_tied_leaders_follow_original_universe_order_and_keep_infinity():
    weights = np.full(8, .04)
    scores = np.array([.2, .2, .2, .2, np.nan, np.inf, 100., -.2])
    original = pd.Series(scores, index=TICKERS)
    leaders = original.where(pd.Series(weights, index=TICKERS).gt(0)).dropna()
    leaders = leaders[leaders.gt(.15)].drop('TQQQ').nlargest(2).index
    expected = weights.copy()
    expected[[TICKERS.index(s) for s in leaders]] += .006
    np.testing.assert_array_equal(math.dual_strength(weights, scores, np.zeros(8), True, 1., False), expected)


@pytest.mark.parametrize('value', [-np.inf, np.nan, np.inf])
def test_native_and_tier2_nonfinite_feature_contracts(value):
    weights = np.full(8, .04)
    held = np.zeros(8)
    high = np.ones(8, dtype=bool)
    forecast = np.full(8, value)
    native = math.ridge_confirm(weights, held, forecast, high)
    tier2 = math.ridge_confirm(weights, held, math.finite_features(forecast), high)
    np.testing.assert_array_equal(native, weights * .5 if value == -np.inf else weights)
    np.testing.assert_array_equal(tier2, weights)
    prices = np.full(8, 110.)
    valid = np.ones(8, dtype=bool)
    fast = np.full(8, 100.)
    vol = np.full(8, .02)
    native = math.band(prices, valid, held, fast, vol, value, 1., weights)
    tier2 = math.band(prices, valid, held, fast, vol, math.finite_features(value), 1., weights)
    assert tier2[7] == 0.
    assert native[7] == (.044000000000000004 if value == -np.inf else 0.)
    native_share = math.blend_share('trend', 100., value, 1., 0., 90.)
    tier2_share = math.blend_share('trend', 100., math.finite_features(value), 1., 0., 90.)
    assert native_share == (.75 if value == -np.inf else .25)
    assert tier2_share == .25


def test_tail_budget_missing_risk_matches_pandas_reduction():
    weights = np.array([.2, .16, .12, .08, .04, .03, .02, .05])
    risk = np.array([np.nan, .05, .02, .03, .01, .02, .03, .02])
    before = pd.Series(weights, index=TICKERS)
    expected = before.copy()
    contribution = pd.Series(risk, index=TICKERS) * before
    maximum = contribution.sum() * .32
    for symbol in contribution[contribution.gt(maximum) & contribution.gt(0)].index:
        expected[symbol] *= maximum / contribution[symbol]
    freed = before.sum() - expected.sum()
    recipients = expected.gt(0) & expected.ge(before - 1e-12) & expected.lt(.22)
    recipients['TQQQ'] = False
    headroom = (.22 - expected[recipients]).clip(upper=.04)
    expected[recipients] += headroom * min(1., freed / headroom.sum())
    np.testing.assert_array_equal(math.tail_budget(weights, risk), expected.to_numpy())
