"""Search-evidence adapter for retrospective overfitting diagnostics."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import math

import numpy as np
import pandas as pd
from scipy.special import ndtri_exp
from scipy.stats import norm

from factorlab.dataset.identity import frame_hash
from factorlab.metrics import overfitting as stats
from factorlab.metrics.robustness import holm_adjust


@dataclass(frozen=True)
class SearchEvidence:
    """Declared scope, not a certification that unrecorded searches never occurred.

    ``candidates`` includes every attempted selectable candidate in this scope,
    including failed, unfinished and unranked attempts. Controls may be included
    with selectable=False. Actual trials count selectable records, not windows,
    simulation paths, endpoints or cost scenarios.
    """

    search_id: str
    scope: str
    return_definition: str
    cost_definition: str
    window_id: str
    window_role: str
    candidates: tuple[dict, ...]
    source_receipts: dict[str, str]
    complete_search_ledger: bool = True
    external_effective_trials: float | None = None
    external_effective_trials_basis: str = ""
    window_identities: dict[str, str] = field(default_factory=dict)

    def __post_init__(self):
        for key in ("search_id", "scope", "return_definition", "cost_definition", "window_id"):
            if not isinstance(getattr(self, key), str) or not getattr(self, key).strip():
                raise ValueError(key + " must be nonempty")
        if self.window_role not in {"TRAIN", "VALIDATION", "TEST", "HISTORICAL_REUSE"}:
            raise ValueError("invalid window_role")
        if any(not isinstance(k, str) or not k or not isinstance(v, str) or not v
               for k, v in self.window_identities.items()):
            raise ValueError("window identities must be nonempty string pairs")
        if not isinstance(self.complete_search_ledger, bool):
            raise ValueError("complete_search_ledger must be boolean")
        if not self.source_receipts or any(not isinstance(v, str) or not v for v in self.source_receipts.values()):
            raise ValueError("nonempty source receipts required")
        ids = []
        for record in self.candidates:
            identifier = record.get("candidate_id")
            if not isinstance(identifier, str) or not identifier:
                raise ValueError("candidate_id must be nonempty")
            ids.append(identifier)
            if not isinstance(record.get("selectable"), bool):
                raise ValueError("selectable must be boolean")
            if record.get("status") not in {"COMPLETED", "FAILED", "UNFINISHED", "NOT_COMPARED", "NOT_COMPUTABLE"}:
                raise ValueError("invalid candidate status")
            if record["status"] != "COMPLETED" and not record.get("reason"):
                raise ValueError("unavailable candidate requires reason")
        if not ids or len(set(ids)) != len(ids):
            raise ValueError("nonempty unique candidate records required")
        actual = sum(r["selectable"] for r in self.candidates)
        if actual < 1:
            raise ValueError("at least one selectable search trial required")
        if self.external_effective_trials is not None:
            value = self.external_effective_trials
            if isinstance(value, bool) or not math.isfinite(value) or not 1 <= value <= actual:
                raise ValueError("external effective trials must lie in [1, actual trials]")
            if not self.external_effective_trials_basis.strip():
                raise ValueError("external effective trials require a basis")


def evaluate_overfitting(evaluator, name, returns, *, search, partitions=8, batch_size=128,
                         benchmark_sharpe=0.0, confidence=0.95):
    """Evaluate an aligned wide net-return panel without selecting a winner.

    Columns are candidate identities and the index consists of normalized session
    dates. Missing observations remain missing. A failed or absent selectable
    candidate blocks full-family CSCV and empirical trial-dispersion DSR.
    """
    from factorlab.evaluation.contracts import EvaluationResult, MetricValue

    if not isinstance(search, SearchEvidence):
        raise TypeError("search must be SearchEvidence")
    if not isinstance(returns, pd.DataFrame) or returns.columns.duplicated().any():
        raise ValueError("returns must be a uniquely named wide DataFrame")
    records = pd.DataFrame(search.candidates)
    declared = set(records.candidate_id)
    if not set(returns.columns).issubset(declared) or "date" in returns.columns:
        raise ValueError("return columns must be declared candidate identities other than date")
    sample = returns.rename_axis("date").reset_index()
    sample = evaluator._sample(sample, ["date"])
    for column in returns.columns:
        series = sample[column]
        if (not pd.api.types.is_numeric_dtype(series) or pd.api.types.is_bool_dtype(series)
                or pd.api.types.is_complex_dtype(series)):
            raise ValueError("returns must be real numeric")
    candidates = records.loc[records.selectable, "candidate_id"].tolist()
    actual = len(candidates)
    kwargs = {"periods_per_year": evaluator.context.periods_per_year,
              "risk_free_rate": evaluator.context.risk_free_rate}
    summaries, rows = {}, []
    for candidate in candidates:
        if candidate in sample:
            values = sample[candidate].to_numpy(dtype=float)
            summary = stats.sharpe_summary(values, **kwargs)
            summaries[candidate] = summary
            row = {"candidate_id": candidate, **asdict(summary)}
            for label, result in (
                ("psr", stats.probabilistic_sharpe_ratio(values, benchmark_sharpe, **kwargs)),
                ("mintrl", stats.minimum_track_record_length(values, benchmark_sharpe, confidence, **kwargs)),
            ):
                row[label] = result.value
                row[label + "_status"] = result.status
                row[label + "_reason"] = result.reason
        else:
            row = {"candidate_id": candidate, "status": "not_computable", "reason": "missing return column"}
        rows.append(row)
    summary_table = pd.DataFrame(rows)
    complete = (search.complete_search_ledger
                and all(records.set_index("candidate_id").loc[c, "status"] == "COMPLETED" for c in candidates)
                and all(c in summaries and summaries[c].status == "ok" for c in candidates))
    metrics, scenarios, split_rows = {}, [], []
    def metric(result):
        return MetricValue(result.value, "OK" if result.status == "ok" else "NOT_COMPUTABLE", result.reason or "")
    for row in rows:
        c = row["candidate_id"]
        for label in ("psr", "mintrl"):
            metrics[c + ":" + label] = MetricValue(row.get(label),
                "OK" if row.get(label + "_status") == "ok" else "NOT_COMPUTABLE",
                row.get(label + "_reason") or row.get("reason") or "")
    correlation = pd.DataFrame()
    reason = "incomplete search ledger, unavailable candidate, missing/nonfinite return or degenerate history"
    if complete and actual >= 2:
        risk_free_period = (1 + evaluator.context.risk_free_rate) ** (1 / evaluator.context.periods_per_year) - 1
        panel = sample[candidates].to_numpy(dtype=float) - risk_free_period
        correlation = pd.DataFrame(np.corrcoef(panel, rowvar=False), index=candidates, columns=candidates)
        trial_variance = float(np.var([summaries[c].sharpe for c in candidates], ddof=1))
        spectral = stats.spectral_participation_rank(panel)
        counts = [("actual_search_count", float(actual), "declared selectable candidate records")]
        if spectral.status == "ok":
            counts.append(("spectral_heuristic", spectral.value, "(trace C)^2 / trace(C^2); not calibrated independent trials"))
        if search.external_effective_trials is not None:
            counts.append(("external_effective_count", search.external_effective_trials, search.external_effective_trials_basis))
        for scenario, count, basis in counts:
            reference = stats.expected_maximum_sharpe(count, trial_variance)
            for candidate in candidates:
                result = stats.deflated_sharpe_ratio(sample[candidate].to_numpy(),
                    trial_count=count, trial_sharpe_variance=trial_variance, **kwargs)
                scenarios.append({"candidate_id": candidate, "scenario": scenario, "trial_count": count,
                    "trial_count_basis": basis, "trial_sharpe_variance": trial_variance,
                    "expected_max_null_sharpe": reference.value,
                    "variance_basis": "sample variance of complete same-window candidate Sharpes",
                    "dsr": result.value, "status": result.status, "reason": result.reason})
                if scenario == "actual_search_count":
                    metrics[candidate + ":dsr"] = metric(result)
        cscv = stats.cscv_pbo(panel, partitions=partitions, batch_size=batch_size)
        metrics["pbo"] = MetricValue(cscv.pbo, "OK" if cscv.status == "ok" else "NOT_COMPUTABLE", cscv.reason or "")
        for i, split in enumerate(cscv.splits):
            split_rows.append({"split": i, **asdict(split)})
        cscv_metadata = {k: v for k, v in asdict(cscv).items() if k != "splits"}
    else:
        for candidate in candidates:
            if complete and actual == 1:
                result = stats.deflated_sharpe_ratio(sample[candidate].to_numpy(),
                    trial_count=1, trial_sharpe_variance=0, **kwargs)
                metrics[candidate + ":dsr"] = metric(result)
                scenarios.append({"candidate_id": candidate, "scenario": "actual_search_count",
                    "trial_count": 1, "trial_count_basis": "single declared search trial",
                    "trial_sharpe_variance": 0.0, "variance_basis": "irrelevant with one trial",
                    "dsr": result.value, "status": result.status, "reason": result.reason})
            else:
                metrics[candidate + ":dsr"] = MetricValue(None, "NOT_COMPUTABLE", reason)
        metrics["pbo"] = MetricValue(None, "NOT_COMPUTABLE", reason if actual >= 2 else "at least two candidates required")
        cscv_metadata = {"status": "not_computable", "reason": metrics["pbo"].reason}
    log_pvalues = []
    for candidate in candidates:
        summary = summaries.get(candidate)
        log_pvalues.append(float(math.log(2) + norm.logsf(abs(summary.sharpe) * math.sqrt(summary.n_obs)))
                           if summary and summary.status == "ok" else np.nan)
    pvalues = np.exp(log_pvalues)
    metrics["minbtl"] = metric(stats.minimum_backtest_length(benchmark_sharpe, actual))
    adjusted_log = stats.bhy_adjust(log_pvalues, family_size=actual, log_p_values=True)
    adjusted = np.exp(adjusted_log)
    holm = holm_adjust(pvalues, family_size=actual)
    family_rows = []
    for i, candidate in enumerate(candidates):
        summary = summaries.get(candidate)
        row = {"candidate_id": candidate, "raw_two_sided_normal_p": pvalues[i],
               "family_bhy_p": adjusted[i], "family_holm_p": holm[i], "family_size": actual,
               "status": summary.status if summary else "not_computable",
               "reason": summary.reason if summary else "missing return column"}
        if summary and summary.status == "ok":
            for method in ("bonferroni", "bhy"):
                haircut = stats.normal_sharpe_haircut(summary.sharpe, summary.n_obs, actual, method=method)
                row["single_" + method + "_sharpe"] = haircut.adjusted_sharpe
                row["single_" + method + "_p"] = haircut.adjusted_p_value
            row["family_bhy_log_p"] = adjusted_log[i]
            row["family_bhy_sharpe"] = float(math.copysign(
                -ndtri_exp(adjusted_log[i] - math.log(2)) / math.sqrt(summary.n_obs), summary.sharpe))
        family_rows.append(row)
    return EvaluationResult(name, "overfitting", evaluator.context, metrics,
        {"daily": sample, "candidates": records, "summary": summary_table,
         "dsr_sensitivity": pd.DataFrame(scenarios), "cscv_splits": pd.DataFrame(split_rows),
         "correlation": correlation, "haircuts": pd.DataFrame(family_rows)},
        {**search.source_receipts, "returns": frame_hash(sample)},
        {"search": asdict(search), "actual_trials": actual, "complete_comparison": complete,
         "cscv": cscv_metadata, "benchmark_sharpe_per_observation": benchmark_sharpe,
         "confidence": confidence, "trial_variance_scope": "same diagnostic window, not unobserved historical tuning",
         "assumptions": ["IID Sharpe asymptotics; not HAC Sharpe inference", "CSCV is not chronological OOS validation",
                         "normal two-sided haircut is not Harvey–Liu simulation", "spectral rank is heuristic"]})
