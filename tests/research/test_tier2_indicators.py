import numpy as np
import pytest

from factorlab.research.external_validation.monte_carlo import (
    _reference_path_indicators, _row_quantile, _simulate_paired_path_strategies,
)
from factorlab.research.external_validation.tier2_indicators import prepare


@pytest.mark.parametrize('account_backend', ['python', 'native'])
@pytest.mark.parametrize('omit', [False, True])
@pytest.mark.parametrize('market', ['random', 'constant', 'missing', 'near_constant'])
def test_array_indicators_match_financial_reference(omit, market, account_backend):
    if account_backend == 'native':
        pytest.importorskip('ziglang')
    rng = np.random.default_rng(1729)
    scale = 1e-10 if market == 'near_constant' else .012
    close = 100 * np.cumprod(1 + rng.normal(.0001, scale, (504, 8)), axis=0)
    sp = 100 * np.cumprod(1 + rng.normal(.0001, scale, 504))
    if market == 'constant':
        close[:] = 100
        sp[:] = 100
    if market == 'missing':
        close[90:100, 2] = np.nan
        close[250, 3] = np.nan
        sp[190:193] = np.nan
    if omit:
        close[:, 1] = np.nan
    eligible = [i for i in range(8) if i != 1 or not omit]
    expected = _reference_path_indicators(close, sp, eligible, _row_quantile)
    actual = prepare(close, sp, eligible, _row_quantile)
    for key in expected:
        np.testing.assert_array_equal(actual[key], expected[key], err_msg=key)
    volume = np.full_like(close, 1e7)
    kwargs = dict(warmup_days=252, omit_sndk=omit, fee_rate=.003,
                  slippage_bps=10., volume_cap_ratio=.0002)
    reference_trace, native_trace = {}, {}
    expected_metrics = _simulate_paired_path_strategies(
        close, close * .999, volume, sp, indicator_backend='reference',
        trace=reference_trace, **kwargs)
    actual_metrics = _simulate_paired_path_strategies(
        close, close * .999, volume, sp, account_backend=account_backend,
        trace=native_trace, **kwargs)
    np.testing.assert_equal(actual_metrics, expected_metrics)
    for version in reference_trace:
        np.testing.assert_array_equal(native_trace[version], reference_trace[version],
                                      err_msg=version)


@pytest.mark.parametrize('seed', [7, 91, 1729])
@pytest.mark.parametrize('capacity', [1e-8, .001, 1.])
def test_native_opening_gaps_cash_constraints_and_missing_execution(seed, capacity):
    pytest.importorskip('ziglang')
    rng = np.random.default_rng(seed)
    close = 100 * np.cumprod(1 + rng.normal(.0005, .03, (504, 8)), axis=0)
    opening = close * rng.lognormal(0, 1.5, close.shape)
    volume = rng.uniform(0, 1e7, close.shape)
    volume[252::15, 2] = 0.
    volume[251::20, 3] = np.nan
    opening[252::10, 4] = np.nan
    opening[252::25, 5] = 0.
    sp = 100 * np.cumprod(1 + rng.normal(.0005, .02, 504))
    kwargs = dict(warmup_days=252, omit_sndk=False, fee_rate=.03,
                  slippage_bps=100., volume_cap_ratio=capacity,
                  initial_capital=1234.)
    reference, native = {}, {}
    expected = _simulate_paired_path_strategies(close, opening, volume, sp,
        indicator_backend='reference', account_backend='python', trace=reference, **kwargs)
    actual = _simulate_paired_path_strategies(close, opening, volume, sp,
        account_backend='native', trace=native, **kwargs)
    np.testing.assert_equal(actual, expected)
    for version in reference:
        np.testing.assert_array_equal(native[version], reference[version], err_msg=version)


@pytest.mark.parametrize('direction', [-1, 0, 1])
def test_native_signal_threshold_neighbors(monkeypatch, direction):
    pytest.importorskip('ziglang')
    from factorlab.research.external_validation import monte_carlo, tier2_indicators
    rng = np.random.default_rng(71)
    close = 100 * np.cumprod(1 + rng.normal(.001, .02, (504, 8)), axis=0)
    sp = 100 * np.cumprod(1 + rng.normal(.001, .01, 504))
    indicators = prepare(close, sp, list(range(8)), _row_quantile)

    def neighbor(value):
        return value if direction == 0 else np.nextafter(value, np.inf if direction > 0 else -np.inf)

    for key, threshold in (('breadth', 2./3.), ('breadth_diff10', .10),
                           ('score42', .15), ('dd42', -.08), ('down_jump', 1.20),
                           ('sp_dd', -.10), ('sp_trend', .5)):
        indicators[key][:] = neighbor(threshold)
    forecast = np.full_like(close, neighbor(-.10))
    monkeypatch.setattr(tier2_indicators, 'prepare', lambda *args: indicators)
    monkeypatch.setattr(monte_carlo, '_fast_ridge_residual_forecast', lambda *args: forecast)
    reference, native = {}, {}
    kwargs = dict(warmup_days=252, omit_sndk=False)
    expected = _simulate_paired_path_strategies(close, close, np.full_like(close, 1e7), sp,
        account_backend='python', trace=reference, **kwargs)
    actual = _simulate_paired_path_strategies(close, close, np.full_like(close, 1e7), sp,
        account_backend='native', trace=native, **kwargs)
    np.testing.assert_equal(actual, expected)
    for version in reference:
        np.testing.assert_array_equal(native[version], reference[version], err_msg=version)


@pytest.mark.parametrize('omit', [False, True])
def test_warmup_exclusion_and_held_missing_close_policy(monkeypatch, omit):
    pytest.importorskip('ziglang')
    from factorlab.research.external_validation import monte_carlo, tier2_indicators
    close = np.full((254, 8), 100.)
    sp = np.full(254, 100.)
    indicators = prepare(close, sp, [i for i in range(8) if i != 1 or not omit], _row_quantile)
    indicators['ma28'][:] = 50.
    indicators['vol21'][:] = .1
    indicators['qqq_ma63'][:] = 50.
    indicators['breadth'][:] = 1.
    indicators['high'][:] = False
    indicators['confirmed'][:] = True
    # Natural rolling warmup remains NaN, outside the evaluation signal sessions.
    assert np.isnan(indicators['sp_long200'][0])
    monkeypatch.setattr(tier2_indicators, 'prepare', lambda *args: indicators)
    monkeypatch.setattr(monte_carlo, '_fast_ridge_residual_forecast', lambda *args: np.zeros_like(close))
    close[-1, 0] = np.nan
    if omit:
        close[:, 1] = np.nan
    traces = []
    metrics = []
    for backend in ('python', 'native'):
        trace = {}
        metrics.append(_simulate_paired_path_strategies(close, np.full_like(close, 100.),
            np.full_like(close, 1e7), sp, warmup_days=252, omit_sndk=omit,
            account_backend=backend, trace=trace))
        traces.append(trace)
    np.testing.assert_equal(metrics[0], metrics[1])
    for version in traces[0]:
        np.testing.assert_array_equal(traces[0][version], traces[1][version])
    v69 = traces[0]['v69']
    import pandas as pd
    from factorlab.strategies.v69_native import NativeV69, TICKERS
    frame = pd.DataFrame(close, columns=TICKERS)
    model = NativeV69(frame, pd.DataFrame(1e7, index=frame.index, columns=TICKERS), omit_sndk=omit)
    model.ma28.iloc[251] = 50.
    model.vol.iloc[251] = .1
    model.qqq_ma63.iloc[251] = 50.
    model.breadth.iloc[251] = 1.
    model.high.iloc[251] = False
    model.confirmed.iloc[251] = True
    prices = frame.iloc[251]
    target = model.targets(251, prices, np.isfinite(prices), pd.Series(0., index=TICKERS))
    np.testing.assert_array_equal(target, v69[0, 30:38])
    # Warmup is accepted, not declared equivalent to Tier-2's finite-feature domain.
    assert np.isfinite(model.targets(0, frame.iloc[0], np.isfinite(frame.iloc[0]),
                                    pd.Series(0., index=TICKERS))).all()
    assert v69[0, 6] > 0
    assert v69[1, 6] == v69[0, 6]
    assert v69[0, 1] - v69[1, 1] == pytest.approx(v69[0, 6] * 100.)
    if omit:
        assert np.all(v69[:, 7] == 0)


def _cold_library(root):
    import tempfile
    from factorlab.research.external_validation.tier2_native import library
    tempfile.tempdir = root
    library.cache_clear()
    library()


def test_concurrent_cold_native_publication(tmp_path):
    pytest.importorskip('ziglang')
    from concurrent.futures import ProcessPoolExecutor
    from multiprocessing import get_context
    with ProcessPoolExecutor(2, mp_context=get_context('spawn')) as pool:
        list(pool.map(_cold_library, [str(tmp_path)] * 2))


def test_backend_selection_without_optional_compiler(monkeypatch):
    from factorlab.research.external_validation import tier2_native

    def absent(name):
        raise tier2_native.PackageNotFoundError(name)

    tier2_native.resolve_accounts.cache_clear()
    monkeypatch.setattr(tier2_native, 'version', absent)
    try:
        assert tier2_native.resolve_accounts().backend == 'tier2-python'
    finally:
        tier2_native.resolve_accounts.cache_clear()
