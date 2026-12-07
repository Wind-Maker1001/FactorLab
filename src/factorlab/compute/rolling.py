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


def covariance(values, market, window):
    # FIXME: Replace uncentered moments with a stable compiled rolling
    # covariance kernel; near-constant windows lose covariance to cancellation.
    # Pairwise preparation excludes either member's missing observation before
    # each individual mean, matching flex_binary_moment/prep_binary.
    x = values + 0 * market[:, None]
    y = market[:, None] + 0 * values
    count = rolling((~np.isnan(x + y)).astype(np.float64), window, 'sum', 0)
    with np.errstate(all='ignore'):
        return (rolling(x * y, window, 'mean') -
                rolling(x, window, 'mean') * rolling(y, window, 'mean')) * (count / (count - 1))


