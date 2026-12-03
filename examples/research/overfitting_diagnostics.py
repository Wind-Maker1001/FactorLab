"""Retrospective diagnostics of the fixed P14-04 net-account candidate family.

Run from the repository with the research extra installed::

    python examples/research/overfitting_diagnostics.py --output docs/validation/p19-01/historical.json
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import time

import pandas as pd

from factorlab.evaluation.overfitting import SearchEvidence
from factorlab.evaluation.research import EvaluationContext, ResearchEvaluation


def run(root: Path, output: Path, partitions: int = 8):
    """Consume frozen account exports, not controls or endpoint test counts."""
    results = {}
    for case in ("base", "double_cost", "execution_stress"):
        source = root / "results/p14-04-alpha-discovery/accounts" / case
        contract = json.loads((source / "frozen-contract.json").read_text(encoding="utf-8"))
        lock = json.loads((source / "validation-selection-lock.json").read_text(encoding="utf-8"))
        selected = {row["candidate"]: row["selected"] for row in lock["decisions"]}
        candidates = [row["id"] for row in contract["config"]["mechanisms"]]
        windows = contract["config"]["windows"]
        paths = {}
        for candidate in candidates:
            frame = pd.read_csv(source / (candidate + "-account-daily.csv"))
            dates = pd.to_datetime(frame.timestamp, utc=True).dt.tz_localize(None).dt.normalize()
            if dates.duplicated().any():
                raise ValueError("duplicate account sessions")
            paths[candidate] = pd.Series(frame["return"].to_numpy(), index=dates)
        panel = pd.DataFrame(paths)
        calendar = pd.date_range(*windows["test"], freq="D", inclusive="left").tz_localize(None)
        if not panel.index.equals(calendar):
            raise ValueError("account evidence does not cover frozen test calendar")
        context = EvaluationContext(dataset_id="P14-04-frozen-accounts", universe_id="P14-04-qualified-universe",
            label="net_account_return", label_id="account-equity-net-fees-funding-slippage",
            benchmark_id="zero-excess-return", calendar=tuple(calendar.strftime("%Y-%m-%d")),
            holding_days=3, periods_per_year=365, source_kind="REAL_CANDIDATE")
        evidence = SearchEvidence(search_id="P14-04-fixed-three:" + case,
            scope="Three fixed selectable mechanisms; excludes unknown earlier research searches",
            return_definition="Daily simple account-equity return, including terminal liquidation and cash days",
            cost_definition="Net of replay fees, funding and execution-price slippage; case=" + case,
            window_id="P14-04-test-20250508-20261101", window_role="HISTORICAL_REUSE",
            window_identities={key: f"[{bounds[0]},{bounds[1]})" for key, bounds in windows.items()},
            candidates=tuple({"candidate_id": c, "selectable": True, "status": "COMPLETED",
                              "selected": selected[c]} for c in candidates),
            source_receipts={"frozen_contract": str((source / "frozen-contract.json").relative_to(root)),
                             "selection_lock": str((source / "validation-selection-lock.json").relative_to(root)),
                             "test_reveal": str((source / "test-reveal.json").relative_to(root)),
                             "source_commit": contract["code_commit"],
                             "frozen_contract_sha256": lock["contract_sha256"],
                             "validation_inference_sha256": lock["validation_inference_sha256"]})
        start = time.perf_counter()
        evaluation = ResearchEvaluation(context).overfitting("P14-04:" + case, panel, search=evidence,
            partitions=partitions, benchmark_sharpe=1 / (365 ** 0.5))
        results[case] = {"evaluation": evaluation.to_dict(), "wall_seconds": time.perf_counter() - start,
                         "selection_lock": lock,
                         "scope_gaps": ["No complete earlier historical strategy-search ledger",
                                        "No published research/validation daily account matrices",
                                        "HISTORICAL_REUSE_NOT_FRESH_OOS"],
                         "minimum_backtest_target_annual_sharpe": 1.0}
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(results, indent=2, allow_nan=False), encoding="utf-8")
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--partitions", type=int, default=8)
    args = parser.parse_args()
    run(args.root, args.output, args.partitions)
