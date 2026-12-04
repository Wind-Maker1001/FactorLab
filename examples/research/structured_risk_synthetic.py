"""Reproduce the five-arm risk/account engineering study, not a financial result."""
from __future__ import annotations

import argparse
from dataclasses import asdict
import json
import math
from pathlib import Path

import pandas as pd

from examples.research.execution_capacity_synthetic import fixture
from factorlab.backtest.execution import AShareExecutionBacktester, ExecutionBacktestConfig
from factorlab.evaluation.overfitting import SearchEvidence
from factorlab.experiments.structured_risk_study import ARMS, RiskStudyProtocol, compare_risk_models
from factorlab.metrics.robustness import RobustnessOptions
from factorlab.portfolio import OptimizationInput, OptimizerConfig, ReturnCalibration


def study_arguments():
    bars, benchmark, predictions, returns, _, _ = fixture()
    inputs = {}
    for date, group in list(predictions.groupby("date"))[::3]:
        symbols = tuple(sorted(group.symbol))
        inputs[date] = OptimizationInput(symbols=symbols, decision_time=date,
            benchmark_weights=pd.Series(1/len(symbols), index=symbols), benchmark_as_of=date,
            benchmark_definition="synthetic equal-weight reference, not an official index",
            expected_returns=group.set_index("symbol").score*.0001,
            expected_return_definition="synthetic daily arithmetic mean fixture",
            expected_return_calibration=ReturnCalibration("synthetic fixed score slope", date, "daily", {"slope": .0001}),
            industries={s: "synthetic_sector" for s in symbols},
            exposures=pd.DataFrame({"size": [-1., 0., 1.]}, index=symbols),
            exposures_as_of=date, exposures_definition="synthetic size fixture")
    first = min(inputs)
    search = SearchEvidence(search_id="p20-04-engineering", scope="five frozen risk estimators",
        return_definition="same account net daily arithmetic returns", cost_definition="same default explicit A-share fees",
        window_id="synthetic-32", window_role="HISTORICAL_REUSE",
        candidates=tuple({"candidate_id": arm, "selectable": True, "status": "UNFINISHED", "reason": "predeclared"} for arm in ARMS),
        source_receipts={"data": "synthetic-execution-capacity-fixture-v1"})
    return dict(inputs=inputs, returns=returns, bars=bars.loc[bars.date >= first],
        benchmark=benchmark.loc[benchmark.date >= first],
        engine_factory=lambda: AShareExecutionBacktester(ExecutionBacktestConfig(initial_cash=100000)),
        optimizer_config=OptimizerConfig(objective="active_mean_variance", investment=.8, max_weight=.6, turnover_limit=1.8),
        protocol=RiskStudyProtocol(lookback=5, factors=2, inference=RobustnessOptions(
            hac_lags=1, bootstrap_block_days=2, bootstrap_repetitions=100, min_valid_days=4, holding_days=1)),
        search=search, source_kind="SYNTHETIC", data_gaps=("synthetic engineering only",))


def json_values(value):
    if isinstance(value, dict):
        return {key: json_values(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_values(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = compare_risk_models(**study_arguments())
    evidence = {"status": result["status"], "source_kind": "SYNTHETIC",
        "financial_validation": "DATA_LIMITED: synthetic accounts are engineering evidence only",
        "undefined_statistics": "NaN encoded as null; statuses retained, not imputed zero",
        "protocol": result["protocol"], "protocol_identity": result["protocol_identity"],
        "execution_identity": result["execution_identity"], "search": asdict(result["search"]),
        "summary": result["summary"].to_dict("records"), "paired": result["paired"], "failures": result["failures"],
        "decisions": result["decisions"],
        "account_rows": {arm: {"nav": len(account.nav), "fills": len(account.trades),
            "rejections": len(account.rejections)} for arm, account in result["executions"].items()}}
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(json_values(evidence), stream, default=str, indent=2, allow_nan=False)
    print(f"{result['status']}: {len(result['executions'])} accounts, {len(result['failures'])} failed arms")


if __name__ == "__main__":
    main()
