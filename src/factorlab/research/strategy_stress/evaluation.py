"""Historical daily-equity evaluation and paired, time-dependent uncertainty."""
from __future__ import annotations

from typing import Any, Mapping

import numpy as np
import pandas as pd

from factorlab.metrics.robustness import bootstrap_uncertainty


RETURN_METRICS = ("net_return", "sharpe", "sortino", "max_drawdown", "cvar")


def _returns_metrics(returns: np.ndarray, periods_per_year: int, cvar_level: float) -> dict[str, float]:
    wealth = np.r_[1.0, np.cumprod(1.0 + returns)]
    volatility = float(np.std(returns, ddof=1)) if len(returns) > 1 else np.nan
    downside = float(np.sqrt(np.mean(np.minimum(returns, 0.0) ** 2)))
    mean = float(np.mean(returns))
    # Fractional boundary mass keeps the expected-shortfall tail exactly sized.
    losses = np.sort(-returns)[::-1]
    mass = len(losses) * (1.0 - cvar_level)
    whole = int(np.floor(mass))
    tail = float(losses[:whole].sum())
    if whole < len(losses):
        tail += (mass - whole) * float(losses[whole])
    return {
        "net_return": float(wealth[-1] - 1.0),
        "sharpe": mean / volatility * np.sqrt(periods_per_year) if volatility > 0 else np.nan,
        "sortino": mean / downside * np.sqrt(periods_per_year) if downside > 0 else np.nan,
        "max_drawdown": float(np.max(1.0 - wealth / np.maximum.accumulate(wealth))),
        "cvar": tail / mass,
    }


def _daily(daily: pd.DataFrame, initial_capital: float) -> np.ndarray:
    if not np.isfinite(initial_capital) or initial_capital <= 0:
        raise ValueError("initial_capital must be finite and positive")
    if daily.empty or not daily.index.is_unique or not daily.index.is_monotonic_increasing:
        raise ValueError("daily must have a nonempty, unique, ordered trading calendar")
    returns = daily["net_return"].to_numpy(dtype=float)
    equity = daily["equity"].to_numpy(dtype=float)
    if not np.isfinite(returns).all() or not np.isfinite(equity).all():
        raise ValueError("daily equity and returns must be finite")
    if (returns < -1).any() or (equity < 0).any():
        raise ValueError("daily returns and equity cannot imply negative wealth")
    expected = initial_capital * np.cumprod(1.0 + returns)
    if not np.allclose(equity, expected, rtol=1e-8, atol=initial_capital * 1e-10):
        raise ValueError("equity must reconcile with returns and initial_capital")
    return returns


def common_metrics(
    daily: pd.DataFrame, fills: pd.DataFrame, *, initial_capital: float,
    periods_per_year: int = 252, cvar_level: float = 0.95,
    diagnostics: Mapping[str, float] | None = None,
) -> dict[str, float]:
    """Use net daily returns and actual fills; turnover is one-way notional / prior NAV.

    Daily columns are ``equity`` and ``net_return`` on the trading-date index.
    Fill columns are ``fee``, ``slippage_cost``, ``notional``; dates may repeat.
    Order-level fill and risk-exit diagnostics are supplied separately, so split
    executions never duplicate requested quantities.
    CVaR is signed expected loss; drawdown is a positive loss fraction.
    """
    if periods_per_year <= 0 or not 0 < cvar_level < 1:
        raise ValueError("periods_per_year and cvar_level must be positive/valid")
    returns = _daily(daily, initial_capital)
    result = _returns_metrics(returns, periods_per_year, cvar_level)
    prior = pd.Series(np.r_[initial_capital, daily["equity"].to_numpy()[:-1]], index=daily.index)
    result.update(costs=0.0, turnover=0.0, fill_count=float(len(fills)))
    if not fills.empty:
        amount_columns = ["fee", "notional"] + (["slippage_cost"] if "slippage_cost" in fills else [])
        numeric = fills[amount_columns].to_numpy(dtype=float)
        if not np.isfinite(numeric).all() or (numeric < 0).any():
            raise ValueError("fill amounts must be finite and nonnegative")
        if not fills.index.isin(daily.index).all():
            raise ValueError("every fill must belong to the daily trading calendar")
        result.update(
            costs=float(fills["fee"].sum() + (fills["slippage_cost"].sum() if "slippage_cost" in fills else 0.0)),
            turnover=float(np.sum(fills["notional"].to_numpy() / prior.reindex(fills.index).to_numpy())),
        )
    if 'slippage_cost' not in fills and diagnostics is not None and 'slippage' in diagnostics:
        result['costs'] += float(diagnostics['slippage'])
    for name in ("fill_rate", "risk_trigger_count", "risk_exit_count", "risk_exit_notional"):
        result[name] = float(diagnostics[name]) if diagnostics is not None and name in diagnostics else np.nan
    return result


def evaluate_replay(result: Any, *, periods_per_year: int = 252, cvar_level: float = 0.95) -> dict[str, float]:
    """Evaluate the adapter's ReplayResult without altering its native evidence."""
    return common_metrics(result.daily, result.fills, initial_capital=result.initial_capital,
                          periods_per_year=periods_per_year, cvar_level=cvar_level,
                          diagnostics=result.diagnostics)


def paired_comparison(
    baseline_daily: pd.DataFrame, candidate_daily: pd.DataFrame, *,
    initial_capital: float, periods_per_year: int = 252, cvar_level: float = 0.95,
    bootstrap_options: Mapping[str, Any] | None = None,
    baseline_fills: pd.DataFrame | None = None, candidate_fills: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Candidate-minus-baseline deltas with shared stationary time-row draws.

    Only historical trading days are resampled, never Monte Carlo trajectories.
    Holm adjustment belongs to the caller's predeclared, complete study family.
    Fill diagnostics have point deltas only, not artificial return-based intervals.
    """
    if not baseline_daily.index.equals(candidate_daily.index):
        raise ValueError("paired comparisons require identical trading calendars")
    if periods_per_year <= 0 or not 0 < cvar_level < 1:
        raise ValueError("invalid metric parameters")
    base = _daily(baseline_daily, initial_capital)
    candidate = _daily(candidate_daily, initial_capital)
    paired = np.column_stack((base, candidate))
    options = dict(bootstrap_options or {})
    if options.get("method", "stationary_bootstrap") != "stationary_bootstrap":
        raise ValueError("paired inference requires stationary_bootstrap")
    options["method"] = "stationary_bootstrap"
    identity = options.pop("identity", "strategy_stress")
    rows = []
    for metric in RETURN_METRICS:
        def statistic(sample: np.ndarray, metric: str = metric) -> float:
            return (_returns_metrics(sample[:, 1], periods_per_year, cvar_level)[metric]
                    - _returns_metrics(sample[:, 0], periods_per_year, cvar_level)[metric])
        inference = bootstrap_uncertainty(paired, statistic, identity=f"{identity}:{metric}", **options)
        rows.append({"metric": metric, "delta": statistic(paired), **inference})
    if (baseline_fills is None) != (candidate_fills is None):
        raise ValueError("both fill tables must be supplied together")
    if baseline_fills is not None:
        before = common_metrics(baseline_daily, baseline_fills, initial_capital=initial_capital,
                                periods_per_year=periods_per_year, cvar_level=cvar_level)
        after = common_metrics(candidate_daily, candidate_fills, initial_capital=initial_capital,
                               periods_per_year=periods_per_year, cvar_level=cvar_level)
        rows.extend({"metric": metric, "delta": after[metric] - before[metric],
                     "bootstrap_status": "NOT_APPLICABLE_FILL_DIAGNOSTIC"}
                    for metric in before if metric not in RETURN_METRICS)
    return pd.DataFrame(rows)


def break_even_cost(
    samples: pd.DataFrame, *, cost_column: str = "cost_multiplier",
    return_column: str = "net_return",
) -> dict[str, Any]:
    """Identify sampled zeros and all sign-change intervals, without fitting a root.

    Samples must be the predeclared cost replay grid for one strategy/scenario.
    Positive sampled returns are retained even after an earlier loss: execution
    changes can make cost responses nonmonotonic or discontinuous.
    """
    ordered = samples[[cost_column, return_column]].sort_values(cost_column)
    values = ordered.to_numpy(dtype=float)
    if not len(values) or not np.isfinite(values).all() or (values[:, 0] < 0).any():
        raise ValueError("cost replay samples must be nonempty, finite, nonnegative costs")
    if ordered[cost_column].duplicated().any():
        raise ValueError("cost replay samples must have unique cost levels")
    costs, returns = values.T
    brackets = [(float(costs[i]), float(costs[i + 1])) for i in range(len(costs) - 1)
                if (returns[i] < 0 < returns[i + 1]) or (returns[i] > 0 > returns[i + 1])]
    zeros = costs[returns == 0].tolist()
    return {"sampled_break_even_costs": zeros, "sign_change_brackets": brackets,
            "profitable_sampled_costs": costs[returns > 0].tolist(),
            "status": "SAMPLED_ZERO" if zeros else "BRACKETED" if brackets else "NOT_IDENTIFIED",
            "interpolated": False}
