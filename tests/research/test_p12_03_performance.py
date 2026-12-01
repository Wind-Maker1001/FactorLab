"""Numerical differential cases for profiled research kernels."""
import numpy as np
import pandas as pd
import pytest


@pytest.mark.parametrize('width', [1, 2, 7, 8, 31])
def test_row_quantile_matches_pandas_with_missing_history(width):
    from factorlab.research.external_validation.monte_carlo import _row_quantile

    rng = np.random.default_rng(1729)
    values = rng.normal(size=(200, width))
    values[rng.random(values.shape) < .3] = np.nan
    values[0] = np.nan
    values[1] = 0.
    values[2] = 1.
    for quantile in (.0, .25, .5, .75, 1.):
        expected = pd.DataFrame(values).quantile(quantile, axis=1).to_numpy()
        actual = _row_quantile(values, quantile)
        np.testing.assert_array_equal(actual, expected)
        np.testing.assert_array_equal(values > actual[:, None], values > expected[:, None])


@pytest.mark.parametrize('flat_market', [False, True])
def test_ridge_windows_preserve_future_isolation_and_flat_market(flat_market):
    from factorlab.research.external_validation.monte_carlo import _fast_ridge_residual_forecast
    rng = np.random.default_rng(1729)
    shape = (600, 8)
    close = 100 * np.exp(np.cumsum(rng.normal(0, .01, shape), axis=0))
    sp = np.full(600, 100.) if flat_market else 100 * np.exp(np.cumsum(rng.normal(0, .01, 600)))
    residual = rng.normal(0, .01, shape)
    score = rng.normal(0, 1, shape)
    risk = rng.uniform(.01, .03, shape)
    breadth = rng.uniform(0, 1, 600)
    close[:40, 1] = np.nan
    args = (close, residual, score, risk, breadth, sp, list(range(8)), list(range(251, 600, 5)))
    expected = _fast_ridge_residual_forecast(*args)
    close[450:] *= rng.uniform(.5, 2, close[450:].shape)
    residual[450:] = 100
    score[450:] = 100
    actual = _fast_ridge_residual_forecast(*args)
    np.testing.assert_array_equal(actual[:450], expected[:450])
    if flat_market:
        assert np.isnan(expected).all()
    else:
        assert np.isfinite(expected[300:450]).any()
