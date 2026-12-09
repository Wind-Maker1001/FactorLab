from decimal import Decimal, localcontext

import numpy as np
import pytest

from factorlab.compute.rolling import covariance, covariance_reference


def decimal_covariance(x, y):
    with localcontext() as context:
        context.prec = 100
        x = [Decimal.from_float(float(v)) for v in x]
        y = [Decimal.from_float(float(v)) for v in y]
        mx, my = sum(x) / len(x), sum(y) / len(y)
        return float(sum((a-mx)*(b-my) for a, b in zip(x, y)) / (len(x)-1))


@pytest.mark.parametrize('backend', [covariance, covariance_reference])
def test_original_counterexample(backend):
    x = 1 + np.array([-1., 0., 1.]) * 1e-9
    actual = backend(x[:, None], x, 3)[-1, 0]
    assert actual > 0
    assert actual == pytest.approx(decimal_covariance(x, x), rel=2e-15, abs=0)


@pytest.mark.parametrize('window', [2, 3, 42, 63])
@pytest.mark.parametrize('offset,scale', [(0., 1.), (1., 1e-9), (1e12, .001),
                                        (0., 1e-150), (0., 1e150)])
def test_decimal_windows(offset, scale, window):
    rng = np.random.default_rng(1729)
    market = offset + scale * rng.normal(size=210)
    values = offset + scale * rng.normal(size=(210, 3))
    values[:, 0] = market
    values[:, 1] = 2 * offset - market
    for backend in (covariance, covariance_reference):
        result = backend(values, market, window)
        assert np.isnan(result[:window-1]).all()
        for end in range(window, len(values)+1, 7):
            for column in range(3):
                x, y = values[end-window:end, column], market[end-window:end]
                expected = decimal_covariance(x, y)
                # Error is normalized by the covariance condition scale, not by 1.
                norm = np.sqrt(decimal_covariance(x, x)) * np.sqrt(decimal_covariance(y, y))
                assert abs(result[end-1, column] - expected) <= 3e-13 * norm


@pytest.mark.parametrize('window', [3, 42, 63])
def test_extreme_observation_leaves_and_long_history(window):
    rng = np.random.default_rng(81)
    market = 1 + rng.normal(0, 1e-9, 20000)
    values = np.column_stack((market, 1 + rng.normal(0, 1e-9, len(market))))
    market[window] = 1e100
    values[window] = [-1e100, 1e100]
    actual = covariance(values, market, window)
    for end in [2*window+1, 2*window+2, 3*window, 1001, 10001, 20000]:
        for j in range(2):
            x, y = values[end-window:end, j], market[end-window:end]
            expected = decimal_covariance(x, y)
            norm = np.sqrt(decimal_covariance(x, x)) * np.sqrt(decimal_covariance(y, y))
            assert abs(actual[end-1, j] - expected) <= 3e-13 * norm


def test_missing_pairs_bounds_constant_and_layouts():
    rng = np.random.default_rng(9)
    values = rng.normal(size=(100, 4))
    market = rng.normal(size=100)
    values[10, 0], values[30, 1], market[50] = np.nan, np.inf, -np.inf
    values[:, 3] = 7.
    expected = covariance_reference(values, market, 7)
    for array in (values, np.asfortranarray(values), values[::-1][::-1],
                  np.repeat(values, 2, axis=1)[:, ::2]):
        actual = covariance(array, market, 7)
        np.testing.assert_allclose(actual, expected, rtol=3e-13, atol=1e-16)
        np.testing.assert_array_equal(np.isnan(actual), np.isnan(expected))
    assert np.isnan(covariance(values, market, 1)).all()
    assert np.isnan(covariance(values, market, 101)).all()
    assert covariance(values[:0], market[:0], 7).shape == (0, 4)
    assert covariance(values[:, :0], market, 7).shape == (100, 0)


def test_symmetry_translation_scaling_and_variance():
    rng = np.random.default_rng(31)
    x, y = rng.normal(size=(2, 250))
    actual = covariance(x[:, None], y, 42)
    np.testing.assert_allclose(actual, covariance(y[:, None], x, 42), rtol=2e-14, atol=1e-16)
    np.testing.assert_allclose(actual, covariance((x+4)[:, None], y-8, 42), rtol=1e-12, atol=2e-16)
    np.testing.assert_allclose(actual * -6, covariance((x*2)[:, None], y*-3, 42), rtol=1e-12, atol=2e-16)
    expected = np.array([np.var(x[i-42:i], ddof=1) for i in range(42, 251)])
    np.testing.assert_allclose(covariance(x[:, None], x, 42)[41:, 0], expected, rtol=2e-14, atol=0)
    x = np.array([-1., 0., 1.])
    y = np.array([1., -2., 1.])
    assert covariance(x[:, None], y, 3)[-1, 0] == 0


@pytest.mark.parametrize('x,y', [([-1e308, 1e308], [-1e-308, 1e-308]),
    ([1e154, -1e154, 0., 0.], [1e154, -1e154, 0., 0.]),
    ([-1e308, 1e308], [1., 2.]), ([1e308, -1e308, 1e308], [1., 2., 3.])])
def test_finite_covariance_at_float64_exponent_boundaries(x, y):
    x, y = np.array(x), np.array(y)
    expected = decimal_covariance(x, y)
    for backend in (covariance, covariance_reference):
        actual = backend(x[:, None], y, len(x))[-1, 0]
        assert actual == pytest.approx(expected, rel=3e-15, abs=0)


def test_unrepresentable_covariance_overflows_consistently():
    x = np.array([-1e308, 1e308])
    for backend in (covariance, covariance_reference):
        assert backend(x[:, None], x, 2)[-1, 0] == np.inf


def test_dataframe_alignment_and_duplicate_matrix_columns():
    import pandas as pd
    from factorlab.compute.operators import rolling_covariance, rolling_covariance_matrix
    frame = pd.DataFrame(np.arange(20.).reshape(10, 2), columns=['x', 'x'])
    pd.testing.assert_frame_equal(rolling_covariance_matrix(frame, 3), frame.rolling(3).cov())
    x, y = pd.Series([1., 2., 4.], index=[1, 3, 5]), pd.Series([2., 4., 8.], index=[1, 2, 5])
    pd.testing.assert_series_equal(rolling_covariance(x, y, 2), x.rolling(2).cov(y))


@pytest.mark.parametrize('scale', [1e-3, 1e-10])
def test_beta_legal_returns_spike_missing_and_zero_variance(scale):
    import pandas as pd
    from factorlab.compute.operators import beta
    market = pd.Series(.001 + scale * np.sin(np.arange(180.)))
    market.iloc[65] = .2
    returns = pd.DataFrame({'self': market, 'opposite': -market})
    actual = beta(returns, market, 21)
    np.testing.assert_allclose(actual['self'].iloc[20:], 1., rtol=1e-14)
    np.testing.assert_allclose(actual['opposite'].iloc[20:], -1., rtol=1e-14)
    returns.loc[100, 'self'] = np.nan
    actual = beta(returns, market, 21)
    assert actual['self'].iloc[100:121].isna().all()
    assert actual['opposite'].iloc[100:121].notna().all()
    assert beta(returns, pd.Series(.001, index=market.index), 21).isna().all().all()


def test_ridge_complete_feature_path_legal_near_constant_spike():
    import pandas as pd
    from factorlab.strategies.qlib_blend_ridge import _compute_base_series, compute_v100_ridge_features
    index = pd.bdate_range('2020-01-01', periods=280)
    market_returns = .001 + 1e-10 * np.sin(np.arange(280.))
    market_returns[90] = .2
    market = pd.Series(100 * np.cumprod(1 + market_returns), index=index)
    close = pd.DataFrame({'A': market, 'B': 80 * np.cumprod(1 - .5 * market_returns)}, index=index)
    _, aligned, breadth, residual, score, risk = _compute_base_series(close, market)
    daily, mm = close.pct_change(fill_method=None), market.pct_change(fill_method=None)
    coefficients = pd.DataFrame(index=index, columns=close.columns, dtype=float)
    for end in range(63, len(index) + 1):
        y = mm.iloc[end-63:end].to_numpy()
        if np.isfinite(y).all():
            for symbol in close:
                x = daily[symbol].iloc[end-63:end].to_numpy()
                coefficients.loc[index[end-1], symbol] = decimal_covariance(x, y) / decimal_covariance(y, y)
    expected_residual = daily - coefficients.clip(-1, 4).mul(mm, axis=0)
    expected_score = expected_residual.rolling(42).sum().div(risk * np.sqrt(42))
    actual = compute_v100_ridge_features(close, residual, score, risk, breadth, aligned)
    expected = compute_v100_ridge_features(close, expected_residual, expected_score, risk, breadth, market)
    pd.testing.assert_frame_equal(actual, expected, rtol=1e-11, atol=1e-14)


def test_no_compiler_is_correct_and_warns(monkeypatch):
    from factorlab.compute import covariance_native
    def absent(_):
        raise covariance_native.PackageNotFoundError('ziglang')
    covariance_native.library.cache_clear()
    monkeypatch.setattr(covariance_native, 'version', absent)
    try:
        with pytest.warns(RuntimeWarning, match=r'O\(N\*M\*W\)'):
            test_original_counterexample(covariance)
    finally:
        covariance_native.library.cache_clear()
