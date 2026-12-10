"""Reusable return and risk statistics for research portfolios."""

from __future__ import annotations

import math
from typing import Iterable

import numpy as np
import pandas as pd


def compound_nav(returns: np.ndarray) -> np.ndarray:
    """Compound simple returns in observation order, including the initial 1.0.

    No observations are filtered and returns at or below -1 are retained.
    """
    return np.r_[1.0, np.cumprod(1.0 + returns)]


def nav_drawdowns(nav: np.ndarray) -> np.ndarray:
    """Signed drawdowns from the supplied NAV's running peak, without validation."""
    return nav / np.maximum.accumulate(nav) - 1.0


def downside_rms(returns: np.ndarray) -> np.float64:
    """Unannualized zero-hurdle downside RMS over all supplied observations."""
    return np.sqrt(np.mean(np.square(np.minimum(returns, 0.0))))


def sample_beta(
    returns: np.ndarray, benchmark: np.ndarray, benchmark_variance: float,
) -> float:
    """Sample covariance / supplied sample variance of already paired observations.

    Missingness and zero-variance eligibility belong to the calling convention.
    """
    return float(np.cov(returns, benchmark, ddof=1)[0, 1] / benchmark_variance)


def _loss_tail(losses, confidence):
    """Linear VaR and fractional-boundary worst-tail mean, including negative losses."""
    var = float(np.quantile(losses, confidence))
    n = len(losses)
    tail_mass = (1 - confidence) * n
    whole = int(np.floor(tail_mass))
    fraction = tail_mass - whole
    needed = whole + (1 if fraction else 0)
    if needed < n:
        kth = n - needed
        descending = np.sort(np.partition(losses, kth)[kth:])[::-1]
    else:
        descending = np.sort(losses)[::-1]
    tail_sum = descending[:whole].sum()
    if fraction:
        tail_sum += fraction * descending[whole]
    return var, float(tail_sum / tail_mass)


def performance(returns, market=None):
    """Crypto daily performance with 365-day annualization and no return filtering.

    Nonfinite returns produce a status-only result; empty returns raise
    ZeroDivisionError. VaR and CVaR are signed returns, with fractional-boundary
    tail weighting. Market beta excludes only nonfinite market observations.
    """
    r = np.asarray(returns, dtype=float)
    if not np.isfinite(r).all():
        return dict(status='NONINVESTABLE_OR_MISSING', days=len(r))
    nav = compound_nav(r)
    drawdown = nav_drawdowns(nav)
    std = r.std(ddof=1) if len(r) > 1 else np.nan
    downside = downside_rms(r)
    annual = nav[-1]**(365/len(r))-1 if nav[-1] > 0 else -1.
    loss_var, loss_es = _loss_tail(-r, .95)
    var = -loss_var
    result = dict(status='OK', days=len(r), net_return=float(nav[-1]-1),
        annual_return=float(annual), max_drawdown=float(-drawdown.min()),
        sharpe=float(r.mean()/std*np.sqrt(365)) if std else None,
        sortino=float(r.mean()/downside*np.sqrt(365)) if downside else None,
        calmar=float(annual/-drawdown.min()) if drawdown.min() else None,
        var_95=var, cvar_95=-loss_es)
    if market is not None:
        m = np.asarray(market, dtype=float)
        joint = np.isfinite(m)
        result['market_beta'] = (sample_beta(r[joint], m[joint], np.var(m[joint], ddof=1))
                                 if joint.sum() > 1 and np.var(m[joint]) else None)
    return result


def _returns(values: Iterable[float]) -> pd.Series:
    series = pd.to_numeric(pd.Series(values, dtype=float), errors="coerce")
    return series.replace([np.inf, -np.inf], np.nan).dropna()


def cumulative_return(returns: Iterable[float]) -> float:
    values = _returns(returns)
    if values.empty:
        return float("nan")
    return float((1.0 + values).prod() - 1.0)


def annualized_return(returns: Iterable[float], periods_per_year: int = 252) -> float:
    """CAGR of a nonnegative-equity simple-return path without external flows.

    A total loss is absorbing. Returns below -100% require an explicit negative-
    equity accounting convention and are outside this annualization domain.
    """
    values = _returns(returns)
    if (values < -1).any():
        raise ValueError('annualized return requires simple returns >= -1')
    if values.empty or periods_per_year <= 0:
        return float("nan")
    if (values == -1).any():
        return -1.0
    growth = float((1.0 + values).prod())
    if growth == 0:
        return -1.0
    return float(growth ** (periods_per_year / float(len(values))) - 1.0)


def annualized_volatility(returns: Iterable[float], periods_per_year: int = 252) -> float:
    values = _returns(returns)
    if len(values) < 2 or periods_per_year <= 0:
        return float("nan")
    return float(values.std(ddof=1) * math.sqrt(periods_per_year))


def sharpe_ratio(
    returns: Iterable[float],
    risk_free_rate: float = 0.0,
    periods_per_year: int = 252,
) -> float:
    values = _returns(returns)
    if len(values) < 2 or periods_per_year <= 0:
        return float("nan")
    daily_risk_free = (1.0 + risk_free_rate) ** (1.0 / periods_per_year) - 1.0
    excess = values - daily_risk_free
    volatility = excess.std(ddof=1)
    if volatility == 0 or pd.isna(volatility):
        return float("nan")
    return float(excess.mean() / volatility * math.sqrt(periods_per_year))


def sortino_ratio(
    returns: Iterable[float],
    risk_free_rate: float = 0.0,
    periods_per_year: int = 252,
) -> float:
    values = _returns(returns)
    if values.empty or periods_per_year <= 0:
        return float("nan")
    daily_risk_free = (1.0 + risk_free_rate) ** (1.0 / periods_per_year) - 1.0
    excess = values - daily_risk_free
    downside_deviation = float(downside_rms(excess.to_numpy(dtype=float)))
    if downside_deviation == 0:
        return float("nan")
    return float(excess.mean() / downside_deviation * math.sqrt(periods_per_year))


def drawdown_series(nav: Iterable[float]) -> pd.Series:
    values = pd.to_numeric(pd.Series(nav, dtype=float), errors="coerce")
    if values.isna().any() or (~np.isfinite(values)).any() or (values < 0).any():
        return pd.Series(np.nan, index=values.index, dtype=float)
    # A normalized strategy begins at 1.0 immediately before its first
    # execution.  The NAV table starts after that execution, so its first row
    # may already include entry fees.  Include the origin in the running peak
    # without changing the returned index/length.
    running_peak = values.cummax().clip(lower=1.0)
    return values / running_peak - 1.0


def maximum_drawdown(nav: Iterable[float]) -> float:
    drawdowns = drawdown_series(nav).dropna()
    if drawdowns.empty:
        return float("nan")
    return float(drawdowns.min())


def calmar_ratio(
    returns: Iterable[float],
    nav: Iterable[float],
    periods_per_year: int = 252,
) -> float:
    annual_return = annualized_return(returns, periods_per_year)
    drawdown = maximum_drawdown(nav)
    if pd.isna(annual_return) or pd.isna(drawdown) or drawdown == 0:
        return float("nan")
    return float(annual_return / abs(drawdown))


def tracking_error(
    strategy_returns: Iterable[float],
    benchmark_returns: Iterable[float],
    periods_per_year: int = 252,
) -> float:
    pair = pd.concat(
        [_returns(strategy_returns).rename("strategy"), _returns(benchmark_returns).rename("benchmark")],
        axis=1,
        join="inner",
    ).dropna()
    if len(pair) < 2 or periods_per_year <= 0:
        return float("nan")
    return float((pair["strategy"] - pair["benchmark"]).std(ddof=1) * math.sqrt(periods_per_year))


def information_ratio(
    strategy_returns: Iterable[float],
    benchmark_returns: Iterable[float],
    periods_per_year: int = 252,
) -> float:
    strategy = pd.Series(strategy_returns, dtype=float)
    benchmark = pd.Series(benchmark_returns, dtype=float)
    pair = pd.concat([strategy.rename("strategy"), benchmark.rename("benchmark")], axis=1, join="inner")
    pair = pair.replace([np.inf, -np.inf], np.nan).dropna()
    if len(pair) < 2 or periods_per_year <= 0:
        return float("nan")
    active = pair["strategy"] - pair["benchmark"]
    error = active.std(ddof=1) * math.sqrt(periods_per_year)
    if error == 0 or pd.isna(error):
        return float("nan")
    return float(active.mean() * periods_per_year / error)


__all__ = [
    "annualized_return",
    "annualized_volatility",
    "calmar_ratio",
    "cumulative_return",
    "compound_nav",
    "downside_rms",
    "nav_drawdowns",
    "performance",
    "sample_beta",
    "drawdown_series",
    "information_ratio",
    "maximum_drawdown",
    "sharpe_ratio",
    "sortino_ratio",
    "tracking_error",
]


def crypto_daily_performance(returns, market=None):
    """365-day annualization for the original crypto daily observation unit."""
    r = np.asarray(returns, dtype=float)
    if not np.isfinite(r).all():
        return dict(status='NONINVESTABLE_OR_MISSING', days=len(r))
    nav = compound_nav(r)
    drawdown = nav_drawdowns(nav)
    std = r.std(ddof=1) if len(r) > 1 else np.nan
    downside = downside_rms(r)
    annual = nav[-1]**(365/len(r))-1 if nav[-1] > 0 else -1.
    loss_var, loss_es = _loss_tail(-r, .95)
    var = -loss_var
    result = dict(status='OK', days=len(r), net_return=float(nav[-1]-1),
        annual_return=float(annual), max_drawdown=float(-drawdown.min()),
        sharpe=float(r.mean()/std*np.sqrt(365)) if std else None,
        sortino=float(r.mean()/downside*np.sqrt(365)) if downside else None,
        calmar=float(annual/-drawdown.min()) if drawdown.min() else None,
        var_95=var, cvar_95=-loss_es)
    if market is not None:
        m = np.asarray(market, dtype=float)
        joint = np.isfinite(m)
        result['market_beta'] = (sample_beta(r[joint], m[joint], np.var(m[joint], ddof=1))
                                 if joint.sum() > 1 and np.var(m[joint]) else None)
    return result

