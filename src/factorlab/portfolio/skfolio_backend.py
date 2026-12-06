"""Lazy research-only skfolio adapters; original mandates remain caller-validated."""
from __future__ import annotations

import numpy as np

from ._contracts import OptimizationError, _invalid


def solve(config, returns, minimum, maximum, matrix, limits, row_names, previous, exits):
    """Return raw solver weights in NAV units, not repaired or renormalized.

    RiskBudgeting and HRP solve unit-investment portfolios. Their variables and
    every applicable mandate are transformed by the declared investment, never
    by a fitted weight sum. Turnover includes forced exits from the universe.
    """
    c = config
    linear = np.array([not name.startswith(("trade:", "turnover_aux")) for name in row_names], dtype=bool)
    matrix, limits = matrix[linear], limits[linear]
    if c.objective == "hrp" and (len(matrix) or c.turnover_limit is not None):
        _invalid("HRP does not support linear exposure or turnover mandates")
    try:
        import skfolio
        from skfolio import RiskMeasure
        from skfolio.moments import EmpiricalCovariance
        from skfolio.optimization import HierarchicalRiskParity, MeanRisk, RiskBudgeting
        from skfolio.prior import EmpiricalPrior
    except ImportError as exc:
        raise OptimizationError("dependency_missing", "install factorlab[research-skfolio] for skfolio objectives") from exc

    unit_budget = c.objective != "cvar"
    scale = c.investment if unit_budget else 1.0
    kwargs = {
        "min_weights": minimum/scale,
        # Unit-budget nonnegative variables cannot exceed one. Intersecting
        # with that implied bound preserves the original feasible set.
        "max_weights": np.minimum(maximum/scale, 1.) if unit_budget else maximum,
        "prior_estimator": EmpiricalPrior(covariance_estimator=EmpiricalCovariance(ddof=1, nearest=False)),
        "raise_on_failure": True,
        "fallback": None,
    }
    if c.objective == "hrp":
        estimator = HierarchicalRiskParity(**kwargs)
    else:
        if len(matrix):
            kwargs.update(left_inequality=matrix*scale, right_inequality=limits)
        kwargs["solver_params"] = {"max_iter": c.max_iterations,
            "tol_gap_abs": min(c.tolerance*.01, 1e-10),
            "tol_gap_rel": min(c.tolerance*.01, 1e-10),
            "tol_feas": min(c.tolerance*.01, 1e-10)}
        if c.turnover_limit is not None:
            import cvxpy as cp

            def turnover_constraint(w):
                # RiskBudgeting's internal variable is homogeneous, before its
                # declared unit-budget conversion; use the same homogeneous cap.
                factor = cp.sum(w) if unit_budget else 1.0
                return cp.norm1(scale*w-previous*factor) <= (c.turnover_limit-exits)*factor

            kwargs["add_constraints"] = turnover_constraint
        if c.objective == "cvar":
            estimator = MeanRisk(risk_measure=RiskMeasure.CVAR, budget=c.investment,
                                 cvar_beta=c.cvar_beta, **kwargs)
        else:
            # Decimal-return variances are much smaller than the logarithmic
            # budget constraint. Scale the objective, not the returns or weights,
            # so absolute conic tolerances resolve allocation ratios accurately.
            variance_scale = float(returns.var(ddof=1).max())
            if variance_scale <= 0:
                raise OptimizationError("invalid_input", "risk budgeting requires positive risk")
            kwargs["scale_objective"] = 1.0/variance_scale
            budget = None if c.objective == "risk_parity" else np.array([c.risk_budget[name] for name in returns.columns])
            estimator = RiskBudgeting(risk_budget=budget, **kwargs)
    try:
        estimator.fit(returns)
        weights = np.asarray(estimator.weights_, dtype=float)*scale
    except Exception as exc:
        raise OptimizationError("solver_failed", f"skfolio {type(estimator).__name__}: {exc}") from exc
    if weights.shape != (len(returns.columns),):
        raise OptimizationError("solver_failed", "skfolio returned an unexpected weight shape")
    return weights, {"status": 0, "success": True, "message": "upstream fit completed",
        "method": f"skfolio.{type(estimator).__name__}", "skfolio_version": skfolio.__version__,
        "investment_scale": scale}
