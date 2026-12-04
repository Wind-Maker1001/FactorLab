"""Decision-clock rolling selection over immutable prediction receipts."""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from factorlab.models.receipts import PredictionReceipt, REUSE, session, utc


@dataclass(frozen=True)
class RollingDefinition:
    rule: str = "latest_available"
    mode: str = "causal_live"
    target_windows: tuple[tuple[str, str], ...] = ()

    def __post_init__(self):
        if self.rule not in {"latest_available", "explicit_target_window"}:
            raise ValueError("unknown rolling rule")
        if self.mode not in {"causal_live", "historical_replay"}:
            raise ValueError("unknown rolling mode")
        windows = tuple((session(date).isoformat(), window) for date, window in self.target_windows)
        if len({date for date, _ in windows}) != len(windows):
            raise ValueError("one explicit window per target required")
        if any(not isinstance(window, str) or not window.strip() for _, window in windows):
            raise ValueError("explicit window identity required")
        if bool(windows) != (self.rule == "explicit_target_window"):
            raise ValueError("target windows required only for explicit rule")
        object.__setattr__(self, "target_windows", windows)


@dataclass(frozen=True)
class RollingResult:
    predictions: pd.DataFrame
    candidates: pd.DataFrame
    coverage: pd.DataFrame
    receipts: tuple[PredictionReceipt, ...]


def assemble_rolling(candidates, *, definition: RollingDefinition,
                     decisions: pd.DataFrame, expected_universe: pd.DataFrame) -> RollingResult:
    """Select versions without labels, then expose gaps without security backfill.

    Latest availability is the maximum required publication clock for the target
    slice, followed by training cutoff and stable artifact/model/window identity.
    Future rows in a receipt never participate in this tiebreak.
    Explicit-window selection applies the same causal admission and tiebreak.
    Replay uses only declared simulated clocks and retains reuse qualification.
    """
    schedule = decisions[["date", "decision_at"]].copy()
    schedule["date"] = [session(value) for value in schedule.date]
    schedule["decision_at"] = [utc(value) for value in schedule.decision_at]
    universe = expected_universe[["date", "symbol"]].copy()
    universe["date"] = [session(value) for value in universe.date]
    if schedule.empty or schedule.date.duplicated().any():
        raise ValueError("one explicit decision per target required")
    if universe.duplicated(["date", "symbol"]).any() or universe.symbol.map(
            lambda value: not isinstance(value, str) or not value.strip()).any():
        raise ValueError("unique expected security identities required")
    if set(universe.date) != set(schedule.date):
        raise ValueError("expected universe required for every decision and no other dates")
    windows = {session(date): window for date, window in definition.target_windows}
    if definition.rule == "explicit_target_window" and set(windows) != set(schedule.date):
        raise ValueError("explicit window required for every decision")
    versions = [(receipt.receipt_id, receipt, receipt.predictions) for receipt in candidates]
    if len({identity for identity, _, _ in versions}) != len(versions):
        raise ValueError("duplicate candidate receipt")
    versions.sort(key=lambda item: item[0])
    audit, output, slices = [], [], {}
    for decision in schedule.sort_values("date").itertuples(index=False):
        eligible = []
        for identity, receipt, frame in versions:
            provenance = receipt.provenance
            rows = frame.loc[frame.date.eq(decision.date)]
            reasons = []
            if provenance.role not in {"test", "inference"}:
                reasons.append("ineligible_role")
            decision_session = decision.decision_at.tz_localize(None).normalize()
            if session(provenance.training_cutoff) >= decision.date or session(provenance.training_cutoff) > decision_session:
                reasons.append("training_cutoff_not_before_target")
            if provenance.max_label_exit is None:
                reasons.append("unknown_label_maturity")
            elif session(provenance.max_label_exit) >= decision.date or session(provenance.max_label_exit) > decision_session:
                reasons.append("labels_not_mature")
            if provenance.selection_used:
                if provenance.selection_label_exit is None:
                    reasons.append("unknown_selection_label_maturity")
                elif session(provenance.selection_label_exit) >= decision.date or session(provenance.selection_label_exit) > decision_session:
                    reasons.append("selection_labels_not_mature")
            if definition.rule == "explicit_target_window" and provenance.window_id != windows[decision.date]:
                reasons.append("wrong_target_window")
            if rows.empty:
                reasons.append("no_target_predictions")
            clocks = []
            if definition.mode == "historical_replay":
                if provenance.qualification != REUSE:
                    reasons.append("replay_requires_historical_reuse")
                fields = ("replay_available_at",)
            else:
                if provenance.qualification == REUSE:
                    reasons.append("historical_reuse_not_live")
                for field in ("training_completed_at", "artifact_available_at"):
                    clock = utc(getattr(provenance, field), optional=True)
                    if clock is None:
                        reasons.append("unknown_" + field)
                    elif clock > decision.decision_at:
                        reasons.append(field + "_after_decision")
                    else:
                        clocks.append(clock)
                fields = ("generated_at", "available_at")
            for field in fields:
                values = rows[field] if definition.mode == "historical_replay" else rows.loc[rows.status.eq("AVAILABLE"), field]
                if values.isna().any():
                    reasons.append("unknown_" + field)
                if values.notna().any():
                    clock = max(values.dropna())
                    clocks.append(clock)
                    if clock > decision.decision_at:
                        reasons.append(field + "_after_decision")
            available = max(clocks) if clocks else None
            record = dict(date=decision.date, decision_at=decision.decision_at,
                          receipt_id=identity, source_ids=receipt.source_ids,
                          model_id=provenance.model_id, artifact_id=provenance.artifact_id,
                          window_id=provenance.window_id, qualification=provenance.qualification,
                          effective_available_at=available, eligible=not reasons,
                          exclusion_reasons=tuple(reasons), selected=False)
            audit.append(record)
            if not reasons:
                stable = (provenance.artifact_id, provenance.model_id, provenance.window_id)
                eligible.append((available, session(provenance.training_cutoff), stable, identity, receipt, rows, record))
        keys = [item[:3] for item in eligible]
        if len(set(keys)) != len(keys):
            raise ValueError("ambiguous publications of the same artifact at a decision")
        chosen = max(eligible, key=lambda item: item[:3]) if eligible else None
        if chosen:
            _, _, _, identity, receipt, rows, record = chosen
            record["selected"] = True
            by_symbol = rows.set_index("symbol")
            slices.setdefault(identity, (receipt, []))[1].append(rows)
        for symbol in sorted(universe.loc[universe.date.eq(decision.date), "symbol"]):
            row = dict(date=decision.date, symbol=symbol, decision_at=decision.decision_at,
                       score=float("nan"), status="MISSING", generated_at=None,
                       available_at=None, replay_available_at=None, receipt_id=None,
                       source_ids=(), model_id=None, artifact_id=None, window_id=None,
                       qualification=None, gap_reason="no_eligible_model")
            if chosen:
                p = receipt.provenance
                row.update(receipt_id=identity, source_ids=receipt.source_ids,
                           model_id=p.model_id, artifact_id=p.artifact_id,
                           window_id=p.window_id, qualification=p.qualification,
                           gap_reason="missing_selected_security")
                if symbol in by_symbol.index:
                    prediction = by_symbol.loc[symbol]
                    row.update({field: prediction[field] for field in (
                        "score", "status", "generated_at", "available_at", "replay_available_at")})
                    row["gap_reason"] = None if row["status"] == "AVAILABLE" else "selected_" + row["status"].lower()
            output.append(row)
    predictions = pd.DataFrame(output)
    coverage = predictions[["date", "symbol", "receipt_id", "status", "gap_reason"]].copy()
    receipts = tuple(PredictionReceipt(receipt.provenance, pd.concat(frames, ignore_index=True),
                                      source_ids=(identity,))
                     for identity, (receipt, frames) in sorted(slices.items()))
    return RollingResult(predictions, pd.DataFrame(audit, columns=[
        "date", "decision_at", "receipt_id", "source_ids", "model_id", "artifact_id",
        "window_id", "qualification", "effective_available_at", "eligible", "exclusion_reasons", "selected"]),
        coverage, receipts)
