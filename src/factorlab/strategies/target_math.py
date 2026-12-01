"""Float64 target math in AAPL, SNDK, BA, C, JPM, GE, TQQQ, QQQ order.

Feature vectors and account-owned holdings use that order; stock-only tilts retain
its first six entries. Callers retain their model validation and policy composition.
"""
import numpy as np

TICKERS = ('AAPL', 'SNDK', 'BA', 'C', 'JPM', 'GE', 'TQQQ', 'QQQ')
BASE_TARGET = np.array([.04, .04, .04, .04, .04, .04, .04 / 3, .04], dtype=np.float64)
V100_LIMIT = .375
EXPOSURE_SCALE = 4
GROSS_LIMIT = .90


def cap(weights, limit, *, gross):
    """Cap using the caller's existing reduction (pandas skipna or NumPy sum)."""
    return weights * (limit / gross) if gross > limit else weights


def band(prices, valid, held, fast, vol, qqq_ma, breadth, target, omit_sndk=False):
    qqq_on = valid[7] and prices[7] > qqq_ma
    bandwidth = .5 * vol
    enter = prices > fast * (1 + bandwidth)
    stay = (held > 0) & (prices >= fast * (1 - bandwidth))
    weights = np.where(enter | stay, target, 0.)
    if qqq_on and breadth >= 2 / 3:
        weights *= 1.10
    if not qqq_on:
        weights[[7, 6]] = 0.
    if omit_sndk:
        weights[1] = 0.
    weights[~valid] = 0.
    return weights


def weak_exit(weights, held, prices, fast, weak):
    return np.where((held > 0) & (prices <= fast), 0., weights) if weak else weights


def confirm_entry(weights, held, high, confirmed):
    return np.where((held <= 0) & high & ~confirmed, 0., weights)


def tilt_fixed_budget(weights, score, fraction):
    active = (weights > 0) & np.isfinite(score)
    if active.sum() < 2:
        return weights
    w = weights[active]
    s = np.clip(score[active], -2, 2)
    centered = s - np.average(s, weights=w)
    result = weights.copy()
    result[active] = w * (1 + fraction * centered / max(1, np.abs(centered).max()))
    return result


def giveback(weights, held, drawdown, relative):
    return np.where((held > 0) & (drawdown < -.08) & (relative < 0), .88 * weights, weights)


def ridge_confirm(weights, held, forecast, high):
    return np.where((forecast < -.10) & high & (held <= 0), .5 * weights, weights)


def dual_strength(weights, score, down_jump, rising, breadth, weak):
    result = weights.copy()
    if rising and breadth >= 2 / 3:
        candidates = np.flatnonzero((weights > 0) & (score > .15) & ~np.isnan(score))
        candidates = candidates[candidates != 6]
        leaders = candidates[np.argsort(-score[candidates], kind='stable')[:2]]
        result[leaders] += .006
    elif weak:
        result = np.where(down_jump > 1.20, .9 * result, result)
    return result


def recovery_defence(weights, drawdown, breadth, trend):
    return weights * .65 if drawdown < -.10 and breadth < .5 and trend < .5 else weights


def half_entry(weights, held):
    return np.where((held <= 0) & (weights > 0), .5 * weights, weights)


def tail_budget(weights, semideviation):
    before = weights.copy()
    result = weights.copy()
    active = np.flatnonzero(result > 0)
    if len(active) < 2:
        return result
    risk = semideviation[active] * result[active]
    maximum = np.nansum(risk) * .32
    for i, value in zip(active, risk):
        if value > maximum and value > 0:
            result[i] *= maximum / value
    freed = before.sum() - result.sum()
    if freed < 1e-12:
        return before
    recipients = (result > 0) & (result >= before - 1e-12) & (result < .22)
    recipients[6] = False
    headroom = np.minimum(.22 - result[recipients], .04)
    if headroom.sum() > 0:
        result[recipients] += headroom * min(1., freed / headroom.sum())
    return result


def fixed_reserve(weights, limit=GROSS_LIMIT, *, compact_sum=False):
    total = weights.sum()
    if total <= 0 or total >= limit - 1e-10:
        return weights
    add = min(limit - total, .10 * total)
    if add <= 0:
        return weights
    recipients = np.where(weights > 0, weights, 0.)
    # Tier-2 historically reduces the compact active array, not the full universe.
    denominator = weights[weights > 0].sum() if compact_sum else recipients.sum()
    if denominator <= 0:
        return weights
    extra = np.minimum(recipients * (add / denominator), .04)
    extra[6] = min(extra[6], .012)
    return weights + extra


def blend_share(rule, market, long, breadth, breadth_change, fast):
    if rule == 'trend':
        return .75 if market > long and breadth >= .5 else .25
    if rule == 'market_recovery':
        return .75 if breadth_change > .10 and market > fast else .40
    raise ValueError(rule)


def finite_features(values):
    """Tier-2 feature contract excludes infinities; native pandas rules do not."""
    return np.where(np.isfinite(values), values, np.nan)
