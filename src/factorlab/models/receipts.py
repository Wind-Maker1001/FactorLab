"""Outcome-independent research prediction receipts and legacy exchange migration.

Scores describe a fitting target or ordering, not executable expected returns.
Historical replay clocks never replace actual artifact/availability evidence.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from pathlib import Path

import numpy as np
import pandas as pd

from factorlab.dataset.identity import json_hash


ROLES = frozenset({"train", "validation", "test", "inference"})
STATUSES = frozenset({"AVAILABLE", "MISSING", "UNAVAILABLE", "FAILED"})
REUSE = "HISTORICAL_REUSE_PSEUDO_OOS"


def utc(value, *, optional=False):
    """Require explicit timezone evidence, normalizing it to UTC."""
    if value is None or pd.isna(value):
        if optional:
            return None
        raise ValueError("timezone-aware timestamp required")
    result = pd.Timestamp(value)
    if result.tzinfo is None:
        raise ValueError("timezone-aware timestamp required")
    return result.tz_convert("UTC")


def session(value):
    result = pd.Timestamp(value)
    if pd.isna(result) or result.tzinfo is not None or result != result.normalize():
        raise ValueError("explicit timezone-naive session date required")
    return result


@dataclass(frozen=True)
class PredictionProvenance:
    """Identity references retain their original namespace, including old bundles.

    Unknown actual times remain None; frozen_at is not training_completed_at.
    max_label_exit is fitting-label maturity; selection_label_exit separately
    records labels consumed by Validation model selection.
    """
    model_id: str
    implementation_id: str
    artifact_id: str
    training_data_id: str
    feature_id: str
    prediction_data_id: str
    training_cutoff: str
    training_completed_at: str | None
    artifact_available_at: str | None
    max_label_exit: str | None
    role: str
    score_semantics: str
    qualification: str
    experiment_id: str
    window_id: str
    preprocessor_id: str | None = None
    input_geometry_id: str | None = None
    selection_label_exit: str | None = None
    selection_used: bool = False

    def __post_init__(self):
        for name in ("model_id", "implementation_id", "artifact_id", "training_data_id",
                     "feature_id", "prediction_data_id", "score_semantics", "qualification",
                     "experiment_id", "window_id"):
            if not isinstance(getattr(self, name), str) or not getattr(self, name).strip():
                raise ValueError("explicit identity/semantics required: " + name)
        if self.role not in ROLES:
            raise ValueError("unknown prediction role")
        session(self.training_cutoff)
        if self.max_label_exit is not None:
            if session(self.max_label_exit) > session(self.training_cutoff):
                raise ValueError("labels mature after training cutoff")
        if self.selection_label_exit is not None:
            session(self.selection_label_exit)
            if not self.selection_used:
                raise ValueError("selection maturity requires declared selection usage")
        completed = utc(self.training_completed_at, optional=True)
        available = utc(self.artifact_available_at, optional=True)
        if completed is not None and available is not None and available < completed:
            raise ValueError("artifact availability precedes training completion")


class PredictionReceipt:
    """One model/artifact/role/window, with unique target-session/security rows.

    Rows require date, symbol, score, status, generated_at, available_at.
    replay_available_at is optional, explicitly declared simulated availability.
    Missing securities must be made visible against a caller-declared universe.
    """
    def __init__(self, provenance: PredictionProvenance, predictions: pd.DataFrame,
                 *, source_ids=()):
        self._provenance = provenance
        frame = predictions.copy()
        required = {"date", "symbol", "score", "status", "generated_at", "available_at"}
        if not frame.columns.is_unique or not required.issubset(frame):
            raise ValueError("complete unique prediction columns required")
        if frame.empty:
            raise ValueError("nonempty prediction receipt required")
        frame["date"] = [session(v) for v in frame.date]
        if frame.symbol.isna().any() or not frame.symbol.map(lambda v: isinstance(v, str) and bool(v.strip())).all():
            raise ValueError("security identity required")
        if frame.duplicated(["date", "symbol"]).any():
            raise ValueError("duplicate prediction identity")
        if not set(frame.status).issubset(STATUSES):
            raise ValueError("unknown prediction status")
        frame["score"] = pd.to_numeric(frame.score, errors="raise").astype(float)
        if np.isinf(frame.score).any() or not np.array_equal(np.isfinite(frame.score), frame.status.eq("AVAILABLE")):
            raise ValueError("only AVAILABLE predictions have finite scores")
        if "replay_available_at" not in frame:
            frame["replay_available_at"] = None
        for name in ("generated_at", "available_at", "replay_available_at"):
            frame[name] = [utc(v, optional=True) for v in frame[name]]
        completed = utc(provenance.training_completed_at, optional=True)
        artifact = utc(provenance.artifact_available_at, optional=True)
        for row in frame.itertuples():
            generated, available = row.generated_at, row.available_at
            if pd.notna(generated) and completed is not None and generated < completed:
                raise ValueError("prediction generation precedes training completion")
            if pd.notna(available):
                if pd.notna(generated) and available < generated:
                    raise ValueError("prediction availability precedes generation")
                if artifact is not None and available < artifact:
                    raise ValueError("prediction availability precedes artifact")
                if completed is not None and available < completed:
                    raise ValueError("prediction availability precedes training completion")
            if pd.notna(row.replay_available_at) and provenance.qualification != REUSE:
                raise ValueError("simulated availability requires historical reuse qualification")
        self._frame = frame.sort_values(["date", "symbol"]).reset_index(drop=True)
        self._source_ids = tuple(source_ids)

    @property
    def provenance(self):
        return self._provenance

    @property
    def predictions(self):
        return self._frame.copy(deep=True)

    @property
    def source_ids(self):
        return self._source_ids

    def to_dict(self):
        records = []
        for row in self._frame.to_dict("records"):
            records.append({key: (None if pd.isna(value) else
                value.isoformat() if isinstance(value, pd.Timestamp) else value)
                for key, value in row.items()})
        return {"schema": "FACTORLAB_PREDICTION_RECEIPT_V1",
                "provenance": asdict(self.provenance),
                "source_ids": list(self.source_ids), "predictions": records}

    @property
    def receipt_id(self):
        return json_hash(self.to_dict())

    def save(self, path):
        """Publish once; retain receipt_id outside the file for trusted reloads."""
        with Path(path).open("x", encoding="utf-8") as stream:
            json.dump({**self.to_dict(), "receipt_id": self.receipt_id}, stream,
                      sort_keys=True, allow_nan=False)

    @classmethod
    def load(cls, path, *, expected_id):
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        recorded = payload.pop("receipt_id")
        if payload["schema"] != "FACTORLAB_PREDICTION_RECEIPT_V1" or json_hash(payload) != recorded or recorded != expected_id:
            raise ValueError("prediction receipt identity mismatch")
        result = cls(PredictionProvenance(**payload["provenance"]),
                     pd.DataFrame(payload["predictions"]), source_ids=payload["source_ids"])
        if result.receipt_id != expected_id:
            raise ValueError("noncanonical prediction receipt")
        return result


def receipt_from_scores(provenance, frame, *, generated_at=None, available_at=None,
                        replay_available_at=None, source_ids=()):
    """Bind completed model scores without fitting or inventing missing clocks."""
    rows = frame[["date", "symbol", "score"]].copy()
    rows["status"] = np.where(rows.score.notna(), "AVAILABLE", "MISSING")
    rows["generated_at"] = generated_at
    rows["available_at"] = available_at
    rows["replay_available_at"] = replay_available_at
    return PredictionReceipt(provenance, rows, source_ids=source_ids)


def upgrade_exchange(frame, *, implementation_id, training_data_id, experiment_id,
                     window_id, source_ids, max_label_exit=None, preprocessor_id=None,
                     input_geometry_id=None, replay_available_at=None,
                     selection_used=True, selection_label_exit=None):
    """Upgrade R01 v1 without rewriting files, identities or historical clocks.

    Legacy prediction_at denotes the signal date, not actual generation. Actual
    generation and artifact publication remain unknown in the old exchange.
    max_label_exit must come from source maturity evidence, never target labels.
    """
    fields = ("model_id", "artifact_id", "data_id", "feature_id", "training_cutoff",
              "training_completed_at", "role", "score_semantics", "qualification")
    values = {}
    for name in fields:
        unique = frame[name].drop_duplicates()
        if len(unique) != 1 or pd.isna(unique.iloc[0]):
            raise ValueError("one model/role/window required: " + name)
        values[name] = unique.iloc[0]
    if values["qualification"] != REUSE:
        raise ValueError("legacy exchange qualification must be preserved")
    provenance = PredictionProvenance(
        model_id=values["model_id"], implementation_id=implementation_id,
        artifact_id=values["artifact_id"], training_data_id=training_data_id,
        feature_id=values["feature_id"], prediction_data_id=values["data_id"],
        training_cutoff=values["training_cutoff"],
        training_completed_at=values["training_completed_at"], artifact_available_at=None,
        max_label_exit=max_label_exit, role="validation" if values["role"] == "valid" else values["role"],
        score_semantics=values["score_semantics"], qualification=values["qualification"],
        experiment_id=experiment_id, window_id=window_id,
        preprocessor_id=preprocessor_id, input_geometry_id=input_geometry_id,
        selection_used=selection_used, selection_label_exit=selection_label_exit)
    rows = frame[["date", "symbol", "score", "status"]].copy()
    rows["generated_at"] = None
    rows["available_at"] = frame.prediction_available_at
    rows["replay_available_at"] = replay_available_at
    return PredictionReceipt(provenance, rows, source_ids=source_ids)
