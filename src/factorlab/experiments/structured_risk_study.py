"""Frozen risk-arm comparison over the existing incremental execution account."""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace
import json

import numpy as np
import pandas as pd

from factorlab.evaluation.execution_risk import execution_diagnostics
from factorlab.evaluation.overfitting import SearchEvidence
from factorlab.evaluation.return_attribution import paired_daily_difference
from factorlab.metrics.risk import (annualized_volatility, information_ratio,
    maximum_drawdown, tracking_error)
from factorlab.metrics.robustness import (RobustnessOptions, bootstrap_uncertainty,
    holm_adjust, mean_uncertainty)
from factorlab.portfolio import OptimizationError, PortfolioOptimizer, estimate_risk
from factorlab.portfolio._contracts import _hash
from factorlab.portfolio.feedback import ExecutionFeedback


ARMS = ("sample", "fixed", "ledoit_wolf", "oas", "pca")


@dataclass(frozen=True)
class RiskStudyProtocol:
    """Parameters declared before outcomes; no selection or Test-driven tuning."""

    lookback: int = 60
    fixed_shrinkage: float = .2
    factors: int = 5
    periods_per_year: int = 252
    cvar_alpha: float = .95
    inference: RobustnessOptions = RobustnessOptions()

    def __post_init__(self):
        if (type(self.lookback) is not int or self.lookback < 2 or type(self.factors) is not int
                or not 1 <= self.factors < self.lookback or not 0 <= self.fixed_shrinkage <= 1
                or type(self.periods_per_year) is not int or self.periods_per_year < 1
                or not 0 < self.cvar_alpha < 1):
            raise ValueError("invalid frozen risk-study protocol")


def compare_risk_models(*, inputs, returns, bars, benchmark, engine_factory,
                        optimizer_config, protocol, search, source_kind, data_gaps,
                        sale_restrictions=()):
    """Run identical predeclared decision inputs through five independent accounts.

    ``inputs`` maps naive local signal-session dates to OptimizationInput carrying
    the same predictions, benchmark and exposure contracts for every arm. Only
    the trailing risk estimator changes. engine_factory creates the same existing
    AShareExecutionBacktester configuration/fees for each initially empty account.
    ExecutionFeedback supplies actual holdings, not previous targets. A failed
    decision terminates that arm: no fallback target or continued financial series.

    ``data_gaps`` is the external qualification audit, not inferred from file
    presence. Nonempty gaps block real execution. SYNTHETIC exercises the research
    chain only; it is never a financial validation. This is not a public model
    comparison CLI or a new backtest engine.
    """
    if source_kind not in {"SYNTHETIC", "QUALIFIED_HISTORICAL"}:
        raise ValueError("explicit synthetic or externally qualified historical data required")
    if not isinstance(search, SearchEvidence) or {c["candidate_id"] for c in search.candidates} != set(ARMS):
        raise ValueError("SearchEvidence must retain all five attempted risk arms")
    if source_kind == "QUALIFIED_HISTORICAL" and data_gaps:
        return {"status": "DATA_LIMITED", "gaps": tuple(data_gaps), "search": search}
    dates = sorted(inputs)
    if not dates or any(pd.Timestamp(date).tzinfo is not None or pd.Timestamp(date) != pd.Timestamp(date).normalize() for date in dates):
        raise ValueError("study decisions require nonempty naive local session dates")
    if any(data.previous_weights is not None or data.risk_model is not None or data.covariance is not None
           or data.returns is not None for data in inputs.values()):
        raise ValueError("study supplies risk and actual holdings; decision templates must omit them")
    protocol_record = {"protocol": asdict(protocol), "optimizer": asdict(optimizer_config),
        "search": asdict(search), "source_kind": source_kind, "decision_dates": [str(d) for d in dates]}
    # The receipt is a configuration identity, not evidence of an unseen Test.
    identity = _hash(protocol_record)
    executions, attributed, failures, decisions, summaries = {}, {}, {}, {}, []
    execution_identity = None
    for arm in ARMS:
        engine = engine_factory()
        account_definition = {"config": asdict(engine.config),
            "fees": [asdict(rule) for rule in engine.fee_schedule.rules],
            "price_limits": [asdict(rule) for rule in engine.price_limit_schedule.rules],
            "scenario": None if engine.research_scenario is None else asdict(engine.research_scenario)}
        account_identity = _hash(json.loads(json.dumps(account_definition, default=str, allow_nan=False)))
        if execution_identity is not None and execution_identity != account_identity:
            raise ValueError("execution configuration and costs must be identical across risk arms")
        execution_identity = account_identity
        session = engine.start_session(bars, benchmark, signal_date=dates[0])
        feedback = ExecutionFeedback(session, PortfolioOptimizer(optimizer_config))
        receipts = []
        for day in pd.DatetimeIndex(benchmark.date).sort_values():
            if day < pd.Timestamp(dates[0]):
                continue
            if day != session.snapshot.as_of.normalize():
                feedback.advance()
            if day not in inputs:
                continue
            template = inputs[day]
            names = sorted(set(template.symbols) | set(template.benchmark_weights.index if template.benchmark_weights is not None else ()))
            window = returns.loc[returns.index <= day, names].tail(protocol.lookback)
            try:
                risk = estimate_risk(window, method=arm, as_of=session.snapshot.as_of,
                    return_period=optimizer_config.return_period, shrinkage=protocol.fixed_shrinkage, factors=protocol.factors)
                data = replace(template, risk_model=risk, decision_time=session.snapshot.as_of)
                decision = feedback.optimize(data, sale_restrictions=tuple(r for r in sale_restrictions
                    if pd.Timestamp(r.known_at) <= session.snapshot.as_of and pd.Timestamp(r.through) >= session.next_execution_date))
            except OptimizationError as exc:
                failures[arm] = {"date": str(day), "status": exc.status, "reason": str(exc), "diagnostics": exc.diagnostics}
                break
            result = decision.optimization
            receipts.append({"date": day, "input_identity": result.input_identity,
                "actual_weights": decision.snapshot.security_weights.to_dict(),
                "target_weights": result.target_weights.to_dict(), "risk_identity": risk.identity,
                "target_turnover": result.turnover, "tracking_error": result.tracking_error,
                "beta": result.beta, "exposures": dict(result.linear_exposures),
                "active_exposures": dict(result.active_exposures), "industries": dict(result.industry_exposures),
                "checks": dict(result.constraint_checks), "solver": dict(result.solver_status)})
        decisions[arm] = receipts
        if arm in failures:
            continue
        result = session.result
        actual = execution_diagnostics(result, initial_cash=engine.config.initial_cash,
            calendar=pd.DatetimeIndex(result.nav.date), decisions=pd.DataFrame(
                [{"signal_date": r["date"], "target_turnover": r["target_turnover"]} for r in receipts]))
        executions[arm], attributed[arm] = result, actual
        daily = actual.daily
        net, bench = daily.net_return.to_numpy(), daily.benchmark_return.to_numpy()
        losses = -net
        threshold = np.quantile(losses, protocol.cvar_alpha)
        summaries.append({"arm": arm, "net_return": actual.summary["net_return"],
            "active_compound_return_difference": float(np.prod(1+net)-np.prod(1+bench)),
            "tracking_error": tracking_error(net, bench, protocol.periods_per_year),
            "information_ratio": information_ratio(net, bench, protocol.periods_per_year),
            "volatility": annualized_volatility(net, protocol.periods_per_year),
            "maximum_drawdown": maximum_drawdown(daily.strategy_nav),
            "historical_cvar_loss": float(losses[losses >= threshold].mean()),
            "costs": actual.summary["costs"], "gross_security_turnover": actual.summary["gross_security_turnover"],
            "target_turnover": sum(r["target_turnover"] for r in receipts),
            "weight_deviation_l1_mean": float(actual.execution.weight_deviation_l1.mean()),
            "solver_failures": 0})
    paired = []
    for arm in ARMS[1:]:
        if "sample" not in attributed or arm not in attributed:
            paired.append({"arm": arm, "status": "NOT_COMPUTABLE", "hac_p_value": np.nan,
                           "reason": "failed arm retained in original hypothesis family"})
            continue
        difference = paired_daily_difference(attributed[arm].daily, attributed["sample"].daily).net_difference.to_numpy()
        uncertainty = mean_uncertainty(difference, signal_dates=len(difference), options=protocol.inference, identity=arm)
        stationary = bootstrap_uncertainty(difference, np.mean,
            mean_block_length=protocol.inference.bootstrap_block_days,
            repetitions=protocol.inference.bootstrap_repetitions,
            random_seed=protocol.inference.random_seed, confidence_level=protocol.inference.confidence_level,
            identity=arm+":paired-net")
        paired.append({"arm": arm, **uncertainty, "stationary": stationary})
    pvalues = [row["hac_p_value"] for row in paired]
    adjusted = holm_adjust(pvalues, family_size=len(ARMS)-1)
    for row, value in zip(paired, adjusted):
        row["holm_hac_p_value"] = float(value)
    search = replace(search, candidates=tuple({**candidate,
        "status": "FAILED" if candidate["candidate_id"] in failures else "COMPLETED",
        **({"reason": failures[candidate["candidate_id"]]["reason"]} if candidate["candidate_id"] in failures else {})}
        for candidate in search.candidates))
    return {"status": "ENGINEERING_ONLY" if source_kind == "SYNTHETIC" else "COMPLETED",
        "protocol": protocol_record, "protocol_identity": identity, "execution_identity": execution_identity,
        "search": search, "summary": pd.DataFrame(summaries), "paired": paired,
        "decisions": decisions, "failures": failures, "executions": executions, "attribution": attributed,
        "constraint_cost_definition": "observed target/fill deviations and costs; no shadow-price or unconstrained causal claim"}
