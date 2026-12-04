"""Frozen contemporaneous score fusion; selection and execution remain separate."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from pathlib import Path
from typing import Mapping

import numpy as np
import pandas as pd

from factorlab.dataset.identity import json_hash
from factorlab.models.receipts import PredictionProvenance, PredictionReceipt, session, utc


@dataclass(frozen=True)
class EnsembleMember:
    member_id: str
    weight: float
    direction: int = 1

    def __post_init__(self):
        if not self.member_id or not np.isfinite(self.weight) or self.weight <= 0 or self.direction not in (-1, 1):
            raise ValueError("named positive-weight member and explicit direction required")


@dataclass(frozen=True)
class EnsembleDefinition:
    """Immutable protocol. Rank uses average percentile ranks; zscore uses ddof=0.

    A sole member is an identity transform (apart from declared direction).
    Renormalization is explicit and per security; default strict never does it.
    Constant standardized/rank cross-sections invalidate the entire date.
    """
    name: str
    version: str
    members: tuple[EnsembleMember, ...]
    method: str
    minimum_members: int
    minimum_security_coverage: float
    minimum_cross_section: int
    missing_policy: str = "strict"

    def __post_init__(self):
        object.__setattr__(self, "members", tuple(self.members))
        if not self.name or not self.version or self.method not in {"score", "zscore", "rank"}:
            raise ValueError("named versioned frozen fusion method required")
        ids = [m.member_id for m in self.members]
        if not ids or len(set(ids)) != len(ids) or not np.isclose(sum(m.weight for m in self.members), 1, rtol=0, atol=1e-12):
            raise ValueError("unique members and weights summing to one required")
        if self.missing_policy not in {"strict", "renormalize"}:
            raise ValueError("unknown missing-member policy")
        if not 1 <= self.minimum_members <= len(ids) or not 0 < self.minimum_security_coverage <= 1 or self.minimum_cross_section < 1:
            raise ValueError("explicit positive coverage requirements required")
        if self.missing_policy == "strict" and self.minimum_members != len(ids):
            raise ValueError("strict fusion requires every member")

    @property
    def definition_id(self):
        return json_hash(asdict(self))

    def save(self, path):
        with Path(path).open("x", encoding="utf-8") as stream:
            json.dump({"definition": asdict(self), "definition_id": self.definition_id},
                      stream, sort_keys=True, allow_nan=False)

    @classmethod
    def load(cls, path, *, expected_id):
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        if payload["definition_id"] != expected_id or json_hash(payload["definition"]) != expected_id:
            raise ValueError("ensemble definition identity mismatch")
        values = payload["definition"]
        values["members"] = tuple(EnsembleMember(**member) for member in values["members"])
        return cls(**values)


@dataclass(frozen=True)
class EnsembleResult:
    definition: EnsembleDefinition
    receipt: PredictionReceipt
    contributions: pd.DataFrame
    coverage: pd.DataFrame

    @property
    def predictions(self):
        return self.receipt.predictions


def _latest(values):
    parsed = [utc(v, optional=True) for v in values]
    if any(v is None for v in parsed):
        return None
    return max(parsed).isoformat()


def fuse_predictions(definition: EnsembleDefinition, receipts: Mapping[str, PredictionReceipt],
                     *, universe: pd.DataFrame, experiment_id: str, window_id: str):
    """Fuse only declared rows; universe is the predeclared coverage denominator.

    This operation does not admit predictions for historical decision making.
    Use causal rolling selection/admission before sending scores to an account.
    """
    ids = [m.member_id for m in definition.members]
    if set(receipts) != set(ids):
        raise ValueError("receipt membership differs from frozen definition")
    expected = universe[["date", "symbol"]].copy()
    expected["date"] = [session(v) for v in expected.date]
    if expected.empty or expected.isna().any().any() or expected.duplicated().any():
        raise ValueError("nonempty unique declared universe required")
    expected = expected.sort_values(["date", "symbol"]).reset_index(drop=True)
    index = pd.MultiIndex.from_frame(expected)
    provenance = [receipts[name].provenance for name in ids]
    if len({p.role for p in provenance}) != 1 or len({p.qualification for p in provenance}) != 1:
        raise ValueError("fusion cannot mix roles or data qualifications")
    if definition.method == "score" and len({p.score_semantics for p in provenance}) != 1:
        raise ValueError("raw score fusion requires common score semantics")
    receipt_ids = {name: receipts[name].receipt_id for name in ids}
    aligned = {}
    for name in ids:
        frame = receipts[name].predictions.set_index(["date", "symbol"])
        if not frame.index.isin(index).all():
            raise ValueError("prediction outside declared universe")
        aligned[name] = frame.reindex(index)
    raw = pd.DataFrame({m.member_id: aligned[m.member_id].score * m.direction for m in definition.members}, index=index).reindex(columns=sorted(ids))
    weights = pd.Series({m.member_id: m.weight for m in definition.members})
    output, contributions, daily = [], [], []
    for date, cross in raw.groupby(level="date", sort=True):
        present = cross.notna()
        member_count = present.sum(axis=1)
        support = member_count.ge(definition.minimum_members)
        if definition.missing_policy == "strict":
            support &= present.all(axis=1)
        values = cross.where(support, np.nan).copy()
        reason = "AVAILABLE"
        if len(ids) > 1 and definition.method in {"zscore", "rank"}:
            for name in ids:
                finite = values[name].dropna()
                if len(finite) < 2 or finite.nunique() < 2:
                    reason = "DEGENERATE_CROSS_SECTION"
                    break
                if definition.method == "zscore":
                    values[name] = (values[name] - finite.mean()) / finite.std(ddof=0)
                else:
                    values[name] = values[name].rank(method="average", pct=True)
        eligible_count = int(support.sum())
        coverage = eligible_count / len(cross)
        if reason == "AVAILABLE" and (coverage < definition.minimum_security_coverage or eligible_count < definition.minimum_cross_section):
            reason = "INSUFFICIENT_COVERAGE"
        effective = present.mul(weights, axis=1).where(support, 0.0)
        if definition.missing_policy == "renormalize":
            effective = effective.div(effective.sum(axis=1).replace(0, np.nan), axis=0).fillna(0)
        if reason != "AVAILABLE":
            effective.loc[:, :] = 0.0
        score = (values.fillna(0) * effective).sum(axis=1).where(support & (reason == "AVAILABLE"))
        for key in cross.index:
            active = [name for name in ids if effective.loc[key, name] > 0]
            generated = _latest([aligned[name].loc[key, "generated_at"] for name in active]) if active else None
            available = _latest([aligned[name].loc[key, "available_at"] for name in active]) if active else None
            replay = _latest([aligned[name].loc[key, "replay_available_at"] for name in active]) if active else None
            output.append({"date": key[0], "symbol": key[1], "score": score.loc[key],
                "status": "AVAILABLE" if pd.notna(score.loc[key]) else "UNAVAILABLE",
                "generated_at": generated, "available_at": available, "replay_available_at": replay})
            for name in ids:
                weight = float(effective.loc[key, name])
                transformed = values.loc[key, name]
                contributions.append({"date": key[0], "symbol": key[1], "member_id": name,
                    "receipt_id": receipt_ids[name], "model_id": receipts[name].provenance.model_id,
                    "declared_weight": float(weights[name]), "effective_weight": weight,
                    "available": bool(present.loc[key, name]), "transformed_score": transformed,
                    "contribution": float(transformed * weight) if weight else 0.0,
                    "reason": reason if reason != "AVAILABLE" else ("AVAILABLE" if weight else "MISSING_MEMBER")})
        daily.append({"date": date, "expected_securities": len(cross),
            "supported_securities": eligible_count, "coverage": coverage,
            "output_securities": int(score.notna().sum()), "reason": reason,
            "minimum_effective_members": int(effective.gt(0).sum(axis=1).min()),
            "maximum_effective_members": int(effective.gt(0).sum(axis=1).max())})
    source_ids = tuple(receipts[name].receipt_id for name in ids)
    p = PredictionProvenance(
        model_id=definition.definition_id, implementation_id="factorlab.frozen_score_fusion.v1",
        artifact_id=json_hash({"definition": definition.definition_id, "receipts": source_ids}),
        training_data_id=json_hash([p.training_data_id for p in provenance]),
        feature_id=json_hash([p.feature_id for p in provenance]),
        prediction_data_id=json_hash([p.prediction_data_id for p in provenance]),
        training_cutoff=max(session(p.training_cutoff) for p in provenance).date().isoformat(),
        training_completed_at=_latest([p.training_completed_at for p in provenance]),
        artifact_available_at=_latest([p.artifact_available_at for p in provenance]),
        max_label_exit=(max(session(p.max_label_exit) for p in provenance).date().isoformat()
                        if all(p.max_label_exit is not None for p in provenance) else None),
        role=provenance[0].role,
        score_semantics=(("reversed_" if definition.members[0].direction == -1 else "") + provenance[0].score_semantics
            if len(ids) == 1 else "frozen_" + definition.method + "_ranking_score_not_expected_return"),
        qualification=provenance[0].qualification, experiment_id=experiment_id, window_id=window_id,
        selection_used=any(p.selection_used for p in provenance),
        selection_label_exit=(max(session(p.selection_label_exit) for p in provenance if p.selection_used).date().isoformat()
            if any(p.selection_used for p in provenance) and all(not p.selection_used or p.selection_label_exit is not None for p in provenance) else None))
    # Actual fusion publication happens now; source availability is retained in attribution.
    now = pd.Timestamp.now(tz="UTC").isoformat()
    rows = pd.DataFrame(output)
    rows["generated_at"] = now
    rows["available_at"] = now
    receipt = PredictionReceipt(p, rows, source_ids=(definition.definition_id, *source_ids))
    return EnsembleResult(definition, receipt, pd.DataFrame(contributions), pd.DataFrame(daily))
