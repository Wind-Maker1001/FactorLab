"""Array-only indicator preparation using the financial reference's rolling kernels."""
from functools import lru_cache
import math

import numpy as np
from pandas._libs.window import aggregations


@lru_cache(maxsize=64)
def _bounds(length, window):
    end = np.arange(1, length + 1, dtype=np.int64)
    start = np.maximum(end - window, 0)
    return start, end


def rolling(values, window, operation, minimum=None):
    values = np.asarray(values, dtype=np.float64)
    prepared = np.where(np.isfinite(values), values, np.nan)
    start, end = _bounds(len(values), window)
    minimum = window if minimum is None else minimum
    function = getattr(aggregations, 'roll_' + operation)
    if values.ndim == 1:
        return function(prepared, start, end, minimum)
    return np.column_stack([function(prepared[:, i], start, end, minimum)
                            for i in range(values.shape[1])])


def covariance(values, market, window):
    # Pairwise preparation excludes either member's missing observation before
    # each individual mean, matching flex_binary_moment/prep_binary.
    x = values + 0 * market[:, None]
    y = market[:, None] + 0 * values
    count = rolling((~np.isnan(x + y)).astype(np.float64), window, 'sum', 0)
    with np.errstate(all='ignore'):
        return (rolling(x * y, window, 'mean') -
                rolling(x, window, 'mean') * rolling(y, window, 'mean')) * (count / (count - 1))


def _std(values, window):
    variance = rolling(values, window, 'var')
    return np.sqrt(np.maximum(variance, 0.))


def prepare(close, sp, eligible, row_quantile):
    ma28 = rolling(close, 28, 'mean')
    ma63 = rolling(close, 63, 'mean')
    ret_np = np.full_like(close, np.nan)
    ret_np[1:] = close[1:] / close[:-1] - 1.
    vol21 = _std(ret_np, 21)
    c_el, m_el = close[:, eligible], ma28[:, eligible]
    ready = np.isfinite(m_el) & np.isfinite(c_el) & (c_el > 0.)
    count = ready.sum(axis=1).astype(np.float64)
    breadth = np.where(count > 0, ((c_el > m_el) & ready).sum(axis=1) / np.maximum(count, 1.), np.nan)
    breadth_diff10 = np.full(len(close), np.nan)
    breadth_diff10[10:] = breadth[10:] - breadth[:-10]
    mvar42 = rolling(ret_np[:, 7], 42, 'var')
    mvar42[mvar42 == 0.] = np.nan
    cov42 = covariance(ret_np[:, eligible], ret_np[:, 7], 42)
    res42 = np.sqrt(np.maximum(rolling(ret_np[:, eligible], 42, 'var') - cov42 ** 2 / mvar42[:, None], 0.))
    high = np.zeros(close.shape, dtype=bool)
    high[:, eligible] = res42 > row_quantile(res42, .75)[:, None]
    cross = close > (ma28 * (1. + .5 * vol21))
    confirmed = cross & np.vstack([np.zeros((1, close.shape[1]), dtype=bool), cross[:-1]])
    sp_fast63 = rolling(sp, 63, 'mean')
    sp_slow126 = rolling(sp, 126, 'mean')
    sp_long200 = rolling(sp, 200, 'mean')
    sp_dd = sp / rolling(sp, 252, 'max', 126) - 1.
    sp_trend = rolling((sp > sp_slow126).astype(np.float64), 10, 'mean')
    mm = np.full(len(sp), np.nan)
    mm[1:] = sp[1:] / sp[:-1] - 1.
    mvar63 = rolling(mm, 63, 'var')
    mvar63[mvar63 == 0.] = np.nan
    beta63 = np.clip(covariance(ret_np, mm, 63) / mvar63[:, None], -1., 4.)
    residual_np = ret_np - beta63 * mm[:, None]
    risk42 = _std(ret_np, 42)
    risk42[risk42 == 0.] = np.nan
    rel10 = rolling(residual_np, 10, 'sum')
    score42 = rolling(residual_np, 42, 'sum') / (risk42 * math.sqrt(42.))
    dd42 = close / rolling(close, 42, 'max') - 1.
    down_sq = np.minimum(ret_np, 0.) ** 2
    downside63 = rolling(down_sq, 63, 'mean')
    semidev63 = np.sqrt(downside63)
    downside63[downside63 == 0.] = np.nan
    down_jump = np.sqrt(rolling(down_sq, 10, 'mean') / downside63)
    return dict(ma28=ma28, qqq_ma63=ma63[:, 7], vol21=vol21,
                breadth=breadth, breadth_diff10=breadth_diff10, high=high,
                confirmed=confirmed, sp_fast63=sp_fast63, sp_slow126=sp_slow126,
                sp_long200=sp_long200, sp_dd=sp_dd, sp_trend=sp_trend,
                residual_np=residual_np, risk42=risk42, rel10=rel10,
                score42=score42, dd42=dd42, down_jump=down_jump, semidev63=semidev63)
