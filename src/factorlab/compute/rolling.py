"""Compiled Pandas-compatible array rolling kernels; time axis is zero."""
from functools import lru_cache

import numpy as np
from pandas._libs.window import aggregations


@lru_cache(maxsize=64)
def _bounds(length, window):
    end = np.arange(1, length + 1, dtype=np.int64)
    start = np.maximum(end - window, 0)
    return start, end


def resolve_rolling(config):
    """Select only implemented CPU paths through the existing compute policy."""
    import pandas as pd
    from .backend import BackendCapability, BackendStatus, Device, resolve_compute
    return resolve_compute(tuple(BackendCapability(
        Device.CPU, name,
        lambda _: BackendStatus(True, version=pd.__version__, runtime_available=True))
        for name in ('pandas-compiled-rolling', 'pandas-reference')), config)


def rolling(values, window, operation, minimum=None, *, backend='pandas-compiled-rolling'):
    values = np.asarray(values, dtype=np.float64)
    prepared = np.where(np.isfinite(values), values, np.nan)
    start, end = _bounds(len(values), window)
    minimum = window if minimum is None else minimum
    if backend == 'pandas-reference':
        import pandas as pd
        frame = pd.Series(prepared) if prepared.ndim == 1 else pd.DataFrame(prepared)
        return getattr(frame.rolling(window, min_periods=minimum), operation)().to_numpy()
    if backend != 'pandas-compiled-rolling':
        raise ValueError('unknown rolling backend')
    function = getattr(aggregations, 'roll_' + operation)
    if values.ndim == 1:
        return function(prepared, start, end, minimum)
    return np.column_stack([function(prepared[:, i], start, end, minimum)
                            for i in range(values.shape[1])])


def covariance_reference(values, market, window):
    """Two-pass centered full-window sample covariance, O(N*M*W).

    Time is axis zero. A missing/nonfinite member invalidates that pair, and
    all window observations must be valid. Output has the asset input's shape.
    """
    import math
    values = np.asarray(values, dtype=np.float64)
    market = np.asarray(market, dtype=np.float64)
    result = np.full(values.shape, np.nan)
    for end in range(window, len(values) + 1):
        y = market[end-window:end]
        for column in range(values.shape[1]):
            x = values[end-window:end, column]
            if window < 2 or not (np.isfinite(x).all() and np.isfinite(y).all()):
                continue
            # Power-of-two normalization prevents intermediate overflow even
            # when a finite covariance combines opposite ends of float64 range.
            ex = math.frexp(float(np.max(np.abs(x))))[1]
            ey = math.frexp(float(np.max(np.abs(y))))[1]
            dx, dy = np.ldexp(x, -ex), np.ldexp(y, -ey)
            dx, dy = dx - dx[0], dy - dy[0]
            mx, my = math.fsum(dx) / window, math.fsum(dy) / window
            centered = math.fsum(float(a - mx) * float(b - my)
                                 for a, b in zip(dx, dy)) / (window - 1)
            with np.errstate(over='ignore', under='ignore'):
                result[end-1, column] = np.ldexp(centered, ex + ey)
    return result


def covariance(values, market, window):
    """Stable full-window pairwise sample covariance, time axis zero.

    The optional native kernel takes amortized O(N*M) time and O(W) scratch.
    Without its compiler the explicitly warned centered reference is used.
    """
    from .covariance_native import library
    values = np.ascontiguousarray(values, dtype=np.float64)
    market = np.ascontiguousarray(market, dtype=np.float64)
    if values.ndim != 2 or market.ndim != 1 or len(values) != len(market):
        raise ValueError('covariance requires (time, assets) and (time,) inputs')
    if not isinstance(window, (int, np.integer)) or isinstance(window, (bool, np.bool_)) or window < 1:
        raise ValueError('window must be a positive integer')
    if window > len(values) or window == 1:
        return np.full(values.shape, np.nan)
    native = library()
    if native is None:
        return covariance_reference(values, market, window)
    result = np.empty(values.shape, dtype=np.float64)
    native.rolling_covariance(values, market, len(values), values.shape[1], window, result)
    return result


