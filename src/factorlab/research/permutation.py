"""Offline market nulls and return-path risk; never a production price model."""
from dataclasses import replace

import numpy as np
import pandas as pd

from factorlab.metrics.robustness import holm_adjust
from factorlab.research.external_validation.replay import MarketPanel
from factorlab.research.monte_carlo.reliability import (
    quantile_interval, summarize_paths, wilson_interval,
)
from factorlab.research.monte_carlo.resampling import stationary_indices


def _rng(seed, path_id):
    if type(seed) is not int or not 0 <= seed < 2**32:
        raise ValueError('seed must be in [0, 2**32)')
    if type(path_id) is not int or path_id < 0:
        raise ValueError('path_id must be a nonnegative integer')
    return np.random.Generator(np.random.PCG64(np.random.SeedSequence(seed, spawn_key=(path_id,))))


def permute_market(market: MarketPanel, *, seed: int, path_id: int,
                   variant: str, start: str, end: str) -> MarketPanel:
    """Permute within contiguous equal-support segments, anchoring each segment.

    Joint bars preserve gap and open-relative OHLC ratios together with volume.
    Independent templates use close-relative OHLC ratios and a separate close
    return permutation. Benchmark returns share the assets' return permutation.
    Mask transitions are boundaries: no return crosses an unavailable calendar
    slot. Anchors and pre-start warmup remain real observations.
    """
    rng = _rng(seed, path_id)
    if variant not in ('joint_bar', 'independent_template'):
        raise ValueError('unknown market permutation variant')
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    if pd.isna(start) or pd.isna(end) or start > end:
        raise ValueError('ordered finite start and end required')
    names = ('close', 'opening', 'high', 'low', 'volume')
    base = market.close
    if (not isinstance(base.index, pd.DatetimeIndex) or not base.index.is_unique
            or not base.index.is_monotonic_increasing or base.index.hasnans
            or tuple(base.columns) != tuple(market.tickers) or not base.columns.is_unique):
        raise ValueError('unique ordered calendar and ticker columns required')
    frames = {}
    for name in names:
        frame = getattr(market, name)
        if not frame.index.equals(base.index) or not frame.columns.equals(base.columns):
            raise ValueError('OHLCV axes must align exactly')
        frames[name] = frame.loc[:end].copy()
    index = frames['close'].index
    if not len(index) or not np.any(index >= start):
        raise ValueError('evaluation window has no observations')
    arrays = {name: frame.to_numpy(dtype=float, copy=True) for name, frame in frames.items()}
    masks = [np.isnan(a) for a in arrays.values()]
    if any(not np.array_equal(masks[0], mask) for mask in masks[1:]):
        raise ValueError('OHLCV missing masks must agree')
    valid = ~masks[0]
    for name, a in arrays.items():
        if not np.isfinite(a[valid]).all() or np.any(a[valid] < (0 if name == 'volume' else np.nextafter(0., 1.))):
            raise ValueError('finite positive OHLC and nonnegative volume required')
    c, o, h, l = (arrays[name] for name in names[:4])
    if np.any(valid & ((h < np.maximum(o, c)) | (l > np.minimum(o, c)))):
        raise ValueError('invalid OHLC ordering')
    benchmark = market.benchmark_close
    if not benchmark.index.is_unique or not benchmark.index.is_monotonic_increasing:
        raise ValueError('benchmark calendar must be unique and ordered')
    bench = benchmark.reindex(index).to_numpy(dtype=float, copy=True)
    bv = ~np.isnan(bench)
    if not np.isfinite(bench[bv]).all() or np.any(bench[bv] <= 0):
        raise ValueError('benchmark must be finite and positive where available')
    support = np.column_stack((valid, bv))
    result = {name: a.copy() for name, a in arrays.items()}
    out_bench = bench.copy()
    first = int(np.flatnonzero(index >= start)[0])
    boundaries = np.r_[first, np.flatnonzero(np.any(support[1:] != support[:-1], axis=1)) + 1, len(index)]
    boundaries = np.unique(boundaries[boundaries >= first])
    for left, right in zip(boundaries[:-1], boundaries[1:]):
        rows = np.arange(left + 1, right)
        if not len(rows):
            continue
        order = rng.permutation(rows)
        template = order if variant == 'joint_bar' else rng.permutation(rows)
        columns = np.flatnonzero(valid[left])
        for j in columns:
            with np.errstate(over='raise', invalid='raise', divide='raise', under='raise'):
                returns = np.log(c[order, j]) - np.log(c[order - 1, j])
                close = np.exp(np.log(c[left, j]) + np.cumsum(returns))
                scale = close / c[template, j]
                # One positive scale preserves exact ordering even at equal OHLC endpoints.
                for name in ('close', 'opening', 'high', 'low'):
                    result[name][rows, j] = arrays[name][template, j] * scale
                result['volume'][rows, j] = arrays['volume'][template, j]
        if bv[left]:
            with np.errstate(over='raise', invalid='raise', divide='raise', under='raise'):
                out_bench[rows] = np.exp(np.log(bench[left]) + np.cumsum(
                    np.log(bench[order]) - np.log(bench[order - 1])))
    return replace(market, **{name: pd.DataFrame(result[name], index=index, columns=base.columns)
                             for name in names},
                   benchmark_close=pd.Series(out_bench, index=index, name=benchmark.name))


# Declared before observing path statistics; shared by all tests in the family.
EMPIRICAL_TIE_RTOL = 1e-12
EMPIRICAL_TIE_ATOL = 1e-14


def empirical_report(observed: dict[str, float], paths: list[dict], *, seed: int,
                     null_hypothesis: str, requested_paths: int) -> dict:
    """Greater-tail plus-one inference with explicit missing-path bounds and Holm."""
    _rng(seed, 0)
    if type(requested_paths) is not int or requested_paths < 1 or len(paths) > requested_paths:
        raise ValueError('positive requested_paths must cover all supplied paths')
    if not null_hypothesis or not observed or not all(np.isfinite(v) for v in observed.values()):
        raise ValueError('finite observed family and named null required')
    ids = set()
    for path in paths:
        path_id = path['path_id']
        if type(path_id) is not int or path_id < 0 or path_id in ids:
            raise ValueError('unique nonnegative path IDs required')
        ids.add(path_id)
        if path['status'] not in ('completed', 'failed'):
            raise ValueError('unknown path status')
        if path['status'] == 'completed':
            stats = path['statistics']
            if set(stats) != set(observed) or not all(np.isfinite(v) for v in stats.values()):
                raise ValueError('completed paths must contain the complete finite statistic family')
    complete = [p for p in paths if p['status'] == 'completed']
    b = len(complete)
    missing = requested_paths - b
    statistics = {}
    for name, value in observed.items():
        sample = np.array([p['statistics'][name] for p in complete], dtype=float)
        k = int(np.sum((sample > value) | np.isclose(
            sample, value, rtol=EMPIRICAL_TIE_RTOL, atol=EMPIRICAL_TIE_ATOL)))
        statistics[name] = dict(observed=float(value), exceedances=k, effective_paths=b,
            p_value=(k + 1) / (b + 1) if b else None,
            requested_p_bounds=dict(lower=(k + 1) / (requested_paths + 1),
                                    upper=(k + missing + 1) / (requested_paths + 1)),
            exceedance_probability_interval=wilson_interval(k, b) if b else None,
            null_quantiles={str(q): quantile_interval(sample, q) for q in (.025, .5, .975)} if b else {})
    adjusted = holm_adjust([statistics[n]['p_value'] if b else np.nan for n in observed],
                           family_size=len(observed))
    upper = holm_adjust([statistics[n]['requested_p_bounds']['upper'] for n in observed],
                       family_size=len(observed))
    for (name, stat), adj, conservative in zip(statistics.items(), adjusted, upper):
        stat['holm_p_value'] = float(adj) if b else None
        stat['holm_requested_upper'] = float(conservative)
    return dict(seed=seed, null_hypothesis=null_hypothesis, alternative='greater', ties='greater_or_numerically_equal',
                tie_tolerance=dict(rtol=EMPIRICAL_TIE_RTOL, atol=EMPIRICAL_TIE_ATOL,
                                   comparison='sample > observed or isclose(sample, observed)'),
                requested_paths=requested_paths, effective_paths=b, failed_paths=len(paths)-b,
                missing_paths=requested_paths-len(paths), status='incomplete' if missing else 'completed',
                paths=paths, statistics=statistics,
                uncertainty_meaning='conditional Monte Carlo uncertainty, not market prediction accuracy')


def resample_returns(returns, *, seed: int, path_id: int, method: str,
                     n_steps: int | None = None, block_length: float = 5) -> np.ndarray:
    """Resample simple returns using shared calendar indices across columns."""
    values = np.asarray(returns, dtype=float)
    if values.ndim not in (1, 2) or not len(values) or not np.isfinite(values).all() or np.any(values < -1):
        raise ValueError('nonempty finite simple returns at least -1 required')
    n = len(values)
    n_steps = n if n_steps is None else n_steps
    if type(n_steps) is not int or n_steps < 1:
        raise ValueError('n_steps must be a positive integer')
    rng = _rng(seed, path_id)
    if method == 'permutation':
        if n_steps != n:
            raise ValueError('without-replacement risk requires the original horizon')
        indices = rng.permutation(n)
    elif method == 'iid':
        indices = rng.integers(n, size=n_steps)
    elif method == 'stationary':
        indices = stationary_indices(n, n_steps, 1, mean_block_length=block_length,
                                     seed=seed, first_path=path_id)[:, 0]
    elif method == 'mbb':
        if type(block_length) is not int or not 1 <= block_length <= n:
            raise ValueError('MBB block_length must be an integer in [1, observations]')
        starts = rng.integers(n - block_length + 1, size=(n_steps + block_length - 1) // block_length)
        indices = (starts[:, None] + np.arange(block_length)).ravel()[:n_steps]
    else:
        raise ValueError('unknown return resampling method')
    return values[indices].copy()


def return_risk_report(returns, *, seed: int, path_ids, method: str,
                       n_steps: int | None = None, block_length: float = 5) -> dict:
    """Return-path risk for a single frozen return stream, not profitability inference."""
    if np.asarray(returns).ndim != 1:
        raise ValueError('risk summary requires one portfolio return stream')
    path_ids = list(path_ids)
    if not path_ids or len(set(path_ids)) != len(path_ids):
        raise ValueError('nonempty unique absolute path IDs required')
    paths = []
    for path_id in path_ids:
        sample = resample_returns(returns, seed=seed, path_id=path_id, method=method,
                                  n_steps=n_steps, block_length=block_length)
        with np.errstate(over='raise', under='raise', invalid='raise'):
            nav = np.r_[1., np.cumprod(1 + sample)]
        drawdown = 1 - nav / np.maximum.accumulate(nav)
        streak = longest = 0
        for loss in sample < 0:
            streak = streak + 1 if loss else 0
            longest = max(longest, streak)
        paths.append(dict(path_id=path_id, nav=nav.tolist(), terminal_nav=float(nav[-1]),
                          maximum_drawdown=float(drawdown.max()), longest_losing_streak=longest))
    summary = summarize_paths([1-p['terminal_nav'] for p in paths],
                              [p['maximum_drawdown'] for p in paths], bootstrap_seed=seed)
    assumptions = {
        'permutation': 'exchangeable return order conditional on the fixed observed multiset',
        'iid': 'independent identically distributed observed-period returns',
        'mbb': 'locally stationary dependence within fixed non-circular blocks',
        'stationary': 'stationary dependence with geometric circular blocks',
    }
    summary['longest_losing_streak_quantiles'] = {
        str(q): quantile_interval([p['longest_losing_streak'] for p in paths], q)
        for q in (.5, .95, .99)
    }
    return dict(method=method, seed=seed, block_length=block_length, paths=paths,
                statistics=summary, profitability_significance=False,
                resampling_assumption=assumptions[method],
                frequency='one step per supplied return observation; no calendar annualization',
                interpretation='conditional return-path risk; not a frozen-strategy market-null test')
