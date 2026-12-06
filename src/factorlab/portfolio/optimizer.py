"""Label-aligned, long-only single-period portfolio optimization."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Mapping

import numpy as np
import pandas as pd
import scipy
from scipy.optimize import Bounds, LinearConstraint, linprog, minimize

from ._contracts import OptimizationError, _hash, _invalid, _labels, _timestamp, _vector
from .risk import DenseRisk, RiskMetadata, StatisticalRisk, estimate_risk
from .weights import equal_weights


@dataclass(frozen=True)
class ReturnCalibration:
    """Caller-declared conversion to expected arithmetic decimal returns.

    method and parameters identify the calibration, including a direct forecast
    model when no score conversion is used. trained_through is its information
    cutoff, not the forecast's realization date.
    """

    method: str
    trained_through: object
    return_period: str
    parameters: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class OptimizerConfig:
    """Weights are NAV fractions; risk and expected returns use one common period."""

    objective: str = "minimum_variance"
    investment: float = 1.0
    max_weight: float = 1.0
    risk_aversion: float = 1.0
    shrinkage: float = 0.0
    industry_bounds: Mapping[str, tuple[float, float]] = field(default_factory=dict)
    industry_deviation: Mapping[str, float] = field(default_factory=dict)
    turnover_limit: float | None = None
    tolerance: float = 1e-8
    max_iterations: int = 1000
    return_period: str = "daily"
    exposure_bounds: Mapping[str, tuple[float, float]] = field(default_factory=dict)
    active_exposure_bounds: Mapping[str, tuple[float, float]] = field(default_factory=dict)
    beta_bounds: tuple[float, float] | None = None
    tracking_error_limit: float | None = None
    benchmark_weight_deviation: float | None = None
    periods_per_year: float | None = None
    risk_budget: Mapping[str, float] = field(default_factory=dict)
    cvar_beta: float = 0.95


@dataclass(frozen=True)
class OptimizationInput:
    """Exactly one risk source, available no later than decision_time.

    symbols defines the target variables, including any untradeable old holdings.
    Risk covers their union with benchmark assets; benchmark-only assets have
    fixed zero target weights, never a renormalized benchmark. Previous holdings
    may additionally contain liquidations. locked_weights are exact NAV weights;
    minimum_weights are floors, not a no-trade contract.
    """

    symbols: tuple[str, ...]
    decision_time: object
    returns: pd.DataFrame | None = None
    covariance: pd.DataFrame | None = None
    covariance_as_of: object | None = None
    scores: pd.Series | None = None
    expected_returns: pd.Series | None = None
    expected_return_definition: str | None = None
    industries: Mapping[str, str] | None = None
    benchmark_industries: Mapping[str, float] | None = None
    previous_weights: pd.Series | None = None
    minimum_weights: pd.Series | None = None
    risk_model: DenseRisk | StatisticalRisk | None = None
    benchmark_weights: pd.Series | None = None
    benchmark_as_of: object | None = None
    benchmark_definition: str | None = None
    exposures: pd.DataFrame | None = None
    exposures_as_of: object | None = None
    exposures_definition: str | None = None
    betas: pd.Series | None = None
    beta_as_of: object | None = None
    beta_definition: str | None = None
    locked_weights: pd.Series | None = None
    expected_return_calibration: ReturnCalibration | None = None


@dataclass(frozen=True)
class OptimizationResult:
    target_weights: pd.Series
    cash_weight: float
    estimated_variance: float
    estimated_volatility: float
    turnover: float | None
    industry_exposures: Mapping[str, float]
    constraint_checks: Mapping[str, bool]
    solver_status: Mapping[str, object]
    config_identity: str
    input_identity: str
    parameters: Mapping[str, object]
    active_weights: pd.Series | None = None
    active_variance: float | None = None
    tracking_error: float | None = None
    annualized_tracking_error: float | None = None
    beta: float | None = None
    linear_exposures: Mapping[str, float] = field(default_factory=dict)
    active_exposures: Mapping[str, float] = field(default_factory=dict)


def _dated(value, decision, label):
    if value is None or _timestamp(value) > decision:
        _invalid(f"{label} must not exceed decision_time")
    return str(_timestamp(value))


def _holdings(series, label, tolerance):
    if not isinstance(series, pd.Series) or not _labels(series.index):
        _invalid(f"{label} require unique string symbols")
    values = _vector(series, sorted(series.index), label)
    if (values < 0).any() or values.sum() > 1+tolerance:
        _invalid(f"{label} must be long-only with sum <= 1")
    return pd.Series(values, index=sorted(series.index))


class PortfolioOptimizer:
    """Solve or validate exact baseline weights without relaxing constraints."""

    def __init__(self, config: OptimizerConfig = OptimizerConfig()):
        self.config = config

    def optimize(self, data: OptimizationInput) -> OptimizationResult:
        c = self.config
        configuration = asdict(c)
        skfolio_objective = c.objective in {"risk_budgeting", "risk_parity", "hrp", "cvar"}
        active_objective = c.objective in {"minimum_active_variance", "active_mean_variance"}
        mean_objective = c.objective in {"mean_variance", "active_mean_variance"}
        if c.objective not in {"equal", "score", "minimum_variance", "mean_variance",
                                "minimum_active_variance", "active_mean_variance",
                                "risk_budgeting", "risk_parity", "hrp", "cvar"}:
            _invalid("unknown objective")
        numeric = [c.investment, c.max_weight, c.risk_aversion, c.shrinkage, c.tolerance]
        if not np.isfinite(numeric).all() or not (0 <= c.investment <= 1 and 0 < c.max_weight <= 1
                and c.risk_aversion > 0 and 0 <= c.shrinkage <= 1 and 0 < c.tolerance <= 1e-5):
            _invalid("invalid budget, cap, risk aversion, shrinkage or tolerance")
        if isinstance(c.max_iterations, bool) or not isinstance(c.max_iterations, int) or c.max_iterations < 1 or not c.return_period:
            _invalid("positive integer max_iterations and return_period required")
        for label, value in (("tracking_error_limit", c.tracking_error_limit),
                             ("benchmark_weight_deviation", c.benchmark_weight_deviation)):
            if value is not None and (not np.isfinite(value) or value < 0):
                _invalid(f"{label} must be finite and nonnegative")
        if c.periods_per_year is not None and (not np.isfinite(c.periods_per_year) or c.periods_per_year <= 0):
            _invalid("periods_per_year must be finite and positive")
        if not all(isinstance(name, str) and name for name in data.symbols):
            _invalid("symbols must be nonempty strings")
        names = sorted(data.symbols)
        if not names or not _labels(pd.Index(names)):
            _invalid("nonempty unique string symbols required")
        n = len(names)
        if not np.isfinite(c.cvar_beta) or not 0 < c.cvar_beta < 1:
            _invalid("cvar_beta must be strictly between zero and one")
        if c.risk_budget:
            if c.objective != "risk_budgeting":
                _invalid("risk_budget is only supported by risk_budgeting")
            values = _vector(pd.Series(c.risk_budget), names, "risk_budget")
            if (values <= 0).any() or abs(values.sum()-1) > c.tolerance:
                _invalid("risk_budget must be strictly positive and sum to one")
        elif c.objective == "risk_budgeting":
            _invalid("risk_budgeting requires explicit risk_budget for every symbol")
        if skfolio_objective:
            if data.returns is None:
                _invalid("skfolio objectives require historical returns")
            if c.investment <= 0:
                _invalid("skfolio objectives require positive investment")
            if c.shrinkage != 0:
                _invalid("skfolio objectives do not support shrinkage")
            if c.tracking_error_limit is not None:
                _invalid("skfolio objectives do not support tracking_error_limit")
        decision = _timestamp(data.decision_time)
        benchmark_series = None
        benchmark_record = None
        if data.benchmark_weights is not None:
            benchmark_series = _holdings(data.benchmark_weights, "benchmark_weights", c.tolerance)
            if not data.benchmark_definition:
                _invalid("benchmark_definition is required")
            benchmark_record = {"weights": benchmark_series.to_dict(),
                "as_of": _dated(data.benchmark_as_of, decision, "benchmark_as_of"),
                "definition": data.benchmark_definition}
        if (active_objective or c.active_exposure_bounds or c.tracking_error_limit is not None
                or c.benchmark_weight_deviation is not None) and benchmark_series is None:
            _invalid("benchmark-relative objectives and constraints require benchmark_weights")
        risk_names = sorted(set(names) | (set(benchmark_series.index) if benchmark_series is not None else set()))
        if sum(source is not None for source in (data.returns, data.covariance, data.risk_model)) != 1:
            _invalid("supply exactly one of returns, covariance and risk_model")
        if data.risk_model is not None:
            if not isinstance(data.risk_model, (DenseRisk, StatisticalRisk)):
                _invalid("unsupported risk_model")
            risk = data.risk_model
        elif data.returns is not None:
            risk = estimate_risk(data.returns, as_of=decision, return_period=c.return_period)
        else:
            cutoff = _dated(data.covariance_as_of, decision, "covariance_as_of")
            risk = DenseRisk(data.covariance, RiskMetadata(cutoff, c.return_period))
        if tuple(risk_names) != risk.symbols:
            _invalid("risk assets must match target and benchmark union")
        _dated(risk.metadata.as_of, decision, "risk as_of")
        if risk.metadata.return_period != c.return_period:
            _invalid("risk return_period differs from optimizer")
        risk_source = risk.record()
        numerical_tolerance = risk.roundoff_tolerance
        diagonal = risk.diagonal
        def risk_mv(vector):
            return (1-c.shrinkage)*risk.matvec(vector)+c.shrinkage*diagonal*vector
        def risk_var(vector):
            return float(vector @ risk_mv(vector))
        indices = np.array([risk_names.index(name) for name in names])
        def embed(vector):
            full = np.zeros(len(risk_names))
            full[indices] = vector
            return full
        wb = (np.zeros(len(risk_names)) if benchmark_series is None else
              benchmark_series.reindex(risk_names, fill_value=0).to_numpy(dtype=float))
        offset = wb if active_objective else np.zeros(len(risk_names))
        scores = None if data.scores is None else _vector(data.scores, names, "scores")
        mu = None if data.expected_returns is None else _vector(data.expected_returns, names, "expected_returns")
        if mean_objective and (mu is None or not data.expected_return_definition):
            _invalid("mean_variance requires explicit expected_returns and their definition")
        calibration = None
        if data.expected_return_calibration is not None:
            calibration = asdict(data.expected_return_calibration)
            if not calibration["method"] or calibration["return_period"] != c.return_period:
                _invalid("expected return calibration requires method and matching return_period")
            calibration["trained_through"] = _dated(calibration["trained_through"], decision, "calibration cutoff")
        if c.objective == "active_mean_variance" and calibration is None:
            _invalid("active_mean_variance requires explicit expected return calibration")
        if c.objective == "score" and (scores is None or (scores < 0).any() or scores.max() <= 0):
            _invalid("score objective requires nonnegative scores with positive total")
        previous, exits, previous_record = None, 0., None
        if data.previous_weights is not None:
            p = _holdings(data.previous_weights, "previous_weights", c.tolerance)
            previous = p.reindex(names, fill_value=0).to_numpy(dtype=float)
            exits = float(p.loc[~p.index.isin(names)].sum())
            previous_record = p.to_dict()
        turnover_active = c.turnover_limit is not None
        if turnover_active and (previous is None or not np.isfinite(c.turnover_limit) or c.turnover_limit < 0):
            _invalid("turnover limit requires previous holdings and a nonnegative finite limit")
        minimum, maximum = np.zeros(n), np.full(n, c.max_weight)
        minimum_record, locked_record = None, None
        if data.minimum_weights is not None:
            floors = _holdings(data.minimum_weights, "minimum_weights", c.tolerance)
            if (floors.loc[~floors.index.isin(names)] > c.tolerance).any():
                raise OptimizationError("infeasible", "locked holding is outside target universe")
            minimum = floors.reindex(names, fill_value=0).to_numpy(dtype=float)
            minimum_record = floors.to_dict()
        if data.locked_weights is not None:
            locked = _holdings(data.locked_weights, "locked_weights", c.tolerance)
            if previous is None:
                _invalid("locked_weights require actual previous_weights")
            if not set(locked.index).issubset(names):
                raise OptimizationError("infeasible", "untradeable holding must remain in target symbols")
            for name, value in locked.items():
                i = names.index(name)
                if abs(value-previous[i]) > c.tolerance:
                    _invalid("locked weight differs from actual previous holding")
                minimum[i], maximum[i] = max(minimum[i], value), min(maximum[i], value)
            locked_record = locked.to_dict()
        if c.benchmark_weight_deviation is not None:
            delta = c.benchmark_weight_deviation
            minimum = np.maximum(minimum, wb[indices]-delta)
            maximum = np.minimum(maximum, wb[indices]+delta)
            outside = np.ones(len(risk_names), dtype=bool)
            outside[indices] = False
            if (wb[outside] > delta+c.tolerance).any():
                raise OptimizationError("infeasible", "benchmark-only asset violates weight deviation")
        if (minimum > maximum).any() or minimum.sum() > c.investment+c.tolerance:
            raise OptimizationError("infeasible", "holding bounds conflict with weight cap or budget",
                diagnostics={"symbols": names, "lower": minimum.tolist(), "upper": maximum.tolist(), "budget": c.investment})
        dimensions = 2*n if turnover_active else n
        rows, limits, row_names = [], [], []
        def interval(label, exposure, lower, upper):
            if not np.isfinite([lower, upper]).all():
                _invalid(f"{label} bounds must be finite")
            if lower > upper:
                raise OptimizationError("infeasible", f"infeasible interval for {label}",
                    diagnostics={"constraint": label, "lower": lower, "upper": upper})
            row = np.r_[exposure, np.zeros(dimensions-n)]
            rows.extend([row, -row]); limits.extend([upper, -lower])
            row_names.extend([f"{label}:upper", f"{label}:lower"])
        industries = dict(data.industries or {})
        benchmark = dict(data.benchmark_industries or {})
        if any(not isinstance(key, str) or not key for key in benchmark):
            _invalid("benchmark industry names must be nonempty strings")
        if benchmark and (not np.isfinite(list(benchmark.values())).all()
                          or any(not 0 <= value <= 1 for value in benchmark.values())
                          or sum(benchmark.values()) > 1+c.tolerance):
            _invalid("benchmark industry exposures must be finite NAV fractions with sum <= 1")
        requested = set(c.industry_bounds) | set(c.industry_deviation)
        if any(not isinstance(key, str) or not key for key in requested):
            _invalid("constraint industry names must be nonempty strings")
        if (requested or data.industries is not None) and (set(industries) != set(risk_names)
                or any(not isinstance(x, str) or not x for x in industries.values())):
            _invalid("industry constraints require complete industry labels across risk assets")
        if benchmark_series is not None and industries:
            derived = {sector: float(sum(wb[i] for i, name in enumerate(risk_names) if industries[name] == sector))
                       for sector in sorted(set(industries.values()))}
            if any(abs(value-derived.get(sector, 0.)) > c.tolerance for sector, value in benchmark.items()):
                _invalid("benchmark industry exposures disagree with benchmark weights")
            benchmark = derived
        for sector in sorted(requested):
            lower, upper = c.industry_bounds.get(sector, (0., 1.))
            if not np.isfinite([lower, upper]).all() or not 0 <= lower <= upper <= 1:
                _invalid("industry bounds must satisfy 0 <= lower <= upper <= 1")
            if sector in c.industry_deviation:
                delta, base = c.industry_deviation[sector], benchmark.get(sector)
                if base is None or not np.isfinite([base, delta]).all() or delta < 0:
                    _invalid("industry deviation requires finite benchmark exposure and nonnegative deviation")
                lower, upper = max(lower, base-delta), min(upper, base+delta)
            interval(f"industry:{sector}", np.array([float(industries[name] == sector) for name in names]), lower, upper)
        exposure_record, exposure_matrix, exposure_names = None, None, []
        if data.exposures is not None:
            frame = data.exposures
            if (not isinstance(frame, pd.DataFrame) or not _labels(frame.index) or not _labels(frame.columns)
                    or set(frame.index) != set(risk_names)):
                _invalid("exposures require unique factors and exactly the risk asset rows")
            exposure_names = sorted(frame.columns)
            try:
                exposure_matrix = frame.loc[risk_names, exposure_names].to_numpy(dtype=float)
            except (TypeError, ValueError):
                _invalid("exposures must be numeric")
            if not np.isfinite(exposure_matrix).all() or not data.exposures_definition:
                _invalid("exposures require finite values and an explicit definition")
            exposure_record = {"values": exposure_matrix.tolist(), "columns": exposure_names,
                "as_of": _dated(data.exposures_as_of, decision, "exposures_as_of"),
                "definition": data.exposures_definition}
        for active, bounds in ((False, c.exposure_bounds), (True, c.active_exposure_bounds)):
            for label, (lower, upper) in sorted(bounds.items()):
                if exposure_matrix is None or label not in exposure_names:
                    _invalid(f"missing exposure {label}")
                vector = exposure_matrix[:, exposure_names.index(label)]
                base = float(vector @ wb) if active else 0.
                interval(f"{'active_exposure' if active else 'exposure'}:{label}", vector[indices], lower+base, upper+base)
        beta_vector, beta_record = None, None
        if data.betas is not None:
            beta_vector = _vector(data.betas, risk_names, "betas")
            if not data.beta_definition:
                _invalid("supplied betas require beta_definition")
            beta_record = {"values": beta_vector.tolist(), "definition": data.beta_definition,
                           "as_of": _dated(data.beta_as_of, decision, "beta_as_of")}
        elif c.beta_bounds is not None:
            if benchmark_series is None:
                _invalid("covariance beta requires benchmark_weights")
            benchmark_variance = risk_var(wb)
            if benchmark_variance <= 0:
                _invalid("covariance beta requires positive benchmark variance")
            beta_vector = risk_mv(wb)/benchmark_variance
            beta_record = {"definition": "covariance_with_weighted_benchmark/benchmark_variance",
                           "as_of": risk.metadata.as_of, "values": beta_vector.tolist()}
        if c.beta_bounds is not None:
            interval("beta", beta_vector[indices], *c.beta_bounds)
        if turnover_active:
            for i in range(n):
                row = np.zeros(dimensions); row[i] = 1; row[n+i] = -1
                rows.extend([row, np.concatenate([-row[:n], row[n:]])])
                limits.extend([previous[i], -previous[i]])
                row_names.extend([f"trade:{names[i]}:positive", f"trade:{names[i]}:negative"])
            rows.append(np.r_[np.zeros(n), np.ones(n)])
            limits.append(c.turnover_limit-exits); row_names.append("turnover_aux")
        a = np.array(rows).reshape((-1, dimensions))
        b = np.array(limits)
        budget = np.r_[np.ones(n), np.zeros(dimensions-n)]
        lower_bounds = np.r_[minimum, np.zeros(dimensions-n)]
        upper_bounds = np.r_[maximum, np.full(dimensions-n, np.inf)]
        bounds = Bounds(lower_bounds, upper_bounds)
        diagnostics = {"constraints": dict(zip(row_names, b.tolist())),
            "symbols": names, "lower": minimum.tolist(), "upper": maximum.tolist(), "budget": c.investment}
        feasible = linprog(np.zeros(dimensions), A_ub=a if len(a) else None,
                           b_ub=b if len(a) else None, A_eq=budget[None, :],
                           b_eq=[c.investment], bounds=list(zip(lower_bounds, upper_bounds)), method="highs")
        if not feasible.success:
            raise OptimizationError("infeasible" if feasible.status == 2 else "solver_failed",
                                    feasible.message, diagnostics=diagnostics)
        constraints = [LinearConstraint(budget[None, :], c.investment, c.investment)]
        if len(a):
            constraints.append(LinearConstraint(a, -np.inf, b))
        options = {"ftol": min(c.tolerance*.01, 1e-12), "maxiter": c.max_iterations}
        risk_scale = max(float(np.max(diagonal)), np.finfo(float).tiny)
        start = feasible.x
        if c.tracking_error_limit is not None:
            def active_risk(x):
                return risk_var(embed(x[:n])-wb)/risk_scale
            def active_gradient(x):
                return np.r_[2*risk_mv(embed(x[:n])-wb)[indices]/risk_scale, np.zeros(dimensions-n)]
            phase = minimize(active_risk, start, jac=active_gradient, method="SLSQP", bounds=bounds,
                             constraints=constraints, options=options)
            if not phase.success:
                raise OptimizationError("solver_failed", f"tracking-error feasibility: {phase.message}", diagnostics=diagnostics)
            if np.sqrt(max(risk_var(embed(phase.x[:n])-wb), 0.)) > c.tracking_error_limit+c.tolerance:
                raise OptimizationError("infeasible", "minimum attainable tracking error exceeds original limit",
                    diagnostics={**diagnostics, "minimum_tracking_error": float(np.sqrt(max(risk_var(embed(phase.x[:n])-wb), 0.))),
                                 "tracking_error_limit": c.tracking_error_limit})
            start = phase.x
            cap = c.tracking_error_limit**2/risk_scale
            constraints.append({"type": "ineq", "fun": lambda x: cap-active_risk(x),
                                "jac": lambda x: -active_gradient(x)})
        if skfolio_objective:
            from .skfolio_backend import solve

            weights, status = solve(c, data.returns.loc[:, names], minimum, maximum,
                a[:, :n], b, row_names, previous, exits)
            solution = np.r_[weights, np.abs(weights-previous)] if turnover_active else weights
        elif c.objective in {"equal", "score"}:
            if c.objective == "equal":
                weights = equal_weights(names).to_numpy()*c.investment
            else:
                normalized = scores/scores.max()
                weights = normalized/normalized.sum()*c.investment
            solution = np.r_[weights, np.abs(weights-previous)] if turnover_active else weights
            status = {"status": 0, "success": True, "message": "exact baseline", "method": "closed_form"}
        else:
            multiplier = c.risk_aversion/2 if mean_objective else 1.
            linear = -mu if mean_objective else np.zeros(n)
            objective_scale = max(multiplier*risk_scale, float(np.max(np.abs(linear))), np.finfo(float).tiny)
            def objective(x):
                return float((multiplier*risk_var(embed(x[:n])-offset)+linear @ x[:n])/objective_scale)
            def gradient(x):
                return np.r_[(2*multiplier*risk_mv(embed(x[:n])-offset)[indices]+linear)/objective_scale,
                             np.zeros(dimensions-n)]
            result = minimize(objective, start, jac=gradient, method="SLSQP", bounds=bounds,
                              constraints=constraints, options=options)
            if not result.success:
                raise OptimizationError("solver_failed", str(result.message),
                    diagnostics={**diagnostics, "solver_status": int(result.status), "iterations": int(result.nit)})
            solution, weights = result.x, result.x[:n]
            status = {"status": int(result.status), "success": True, "message": str(result.message),
                      "method": "SLSQP", "iterations": int(result.nit)}
        turnover = None if previous is None else float(np.abs(weights-previous).sum()+exits)
        active = None if benchmark_series is None else embed(weights)-wb
        active_variance = None if active is None else max(risk_var(active), 0.)
        te = None if active is None else float(np.sqrt(active_variance))
        checks = {"finite": bool(np.isfinite(weights).all()),
                  "budget": bool(abs(weights.sum()-c.investment) <= c.tolerance),
                  "long_only": bool(weights.min() >= -c.tolerance),
                  "max_weight": bool(weights.max() <= c.max_weight+c.tolerance),
                  "holding_bounds": bool(((weights >= minimum-c.tolerance) & (weights <= maximum+c.tolerance)).all())}
        checks.update({label: bool(row @ solution <= bound+c.tolerance) for label, row, bound in zip(row_names, a, b)})
        if minimum_record is not None:
            checks["minimum_weights"] = bool((weights >= minimum-c.tolerance).all())
        if turnover_active:
            checks["turnover"] = bool(turnover <= c.turnover_limit+c.tolerance)
        if c.tracking_error_limit is not None:
            checks["tracking_error"] = bool(te <= c.tracking_error_limit+c.tolerance)
        if not all(checks.values()):
            raise OptimizationError("infeasible" if c.objective in {"equal", "score"} else "solver_failed",
                "returned weights violate constraints", diagnostics={**diagnostics, "checks": checks})
        exposures = {sector: float(sum(weights[i] for i, name in enumerate(names) if industries[name] == sector))
                     for sector in sorted(set(industries.values()))}
        linear_exposures = {} if exposure_matrix is None else dict(zip(exposure_names, (embed(weights) @ exposure_matrix).tolist()))
        active_exposures = {} if exposure_matrix is None or active is None else dict(zip(exposure_names, (active @ exposure_matrix).tolist()))
        variance = max(risk_var(embed(weights)), 0.)
        record = {"symbols": names, "decision_time": str(decision), "risk": risk_source,
                  "scores": None if scores is None else scores.tolist(), "expected_returns": None if mu is None else mu.tolist(),
                  "expected_return_definition": data.expected_return_definition, "return_calibration": calibration,
                  "industries": industries, "benchmark_industries": benchmark, "benchmark": benchmark_record,
                  "previous_weights": previous_record, "minimum_weights": minimum_record,
                  "locked_weights": locked_record, "exposures": exposure_record, "beta": beta_record}
        parameters = {"config": configuration, "inputs": record, "numpy": np.__version__, "scipy": scipy.__version__,
                      "covariance_roundoff_tolerance": numerical_tolerance,
                      "risk_storage_bytes": risk.storage_bytes, "risk_representation": type(risk).__name__}
        return OptimizationResult(pd.Series(weights, index=pd.Index(names, name="symbol"), name="target_weight"),
            1-c.investment, variance, float(np.sqrt(variance)), turnover, exposures, checks, status,
            _hash(configuration), _hash(record), parameters,
            None if active is None else pd.Series(active, index=risk_names, name="active_weight"),
            active_variance, te, None if te is None or c.periods_per_year is None else te*np.sqrt(c.periods_per_year),
            None if beta_vector is None else float(embed(weights) @ beta_vector), linear_exposures, active_exposures)
