"""Typed historical-evaluation inputs, results, and observation validation."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import math
from typing import Any, Mapping

import numpy as np
import pandas as pd


EVIDENCE = (
    "NO LIVE MONEY", "PIT_UNVERIFIED", "HFQ_UNVERIFIED", "FORMAL_ADMISSION_BLOCKED",
)


@dataclass(frozen=True)
class EvaluationContext:
    """Caller-declared identities and estimand; identities do not certify admission.

    ``calendar`` is the complete, ordered trading calendar of the test window.
    ``risk_free_rate`` is an effective annual rate; ICIR remains unannualized.
    Different benchmarks/horizons require separate comparison groups.
    """

    dataset_id: str
    universe_id: str
    label: str
    label_id: str
    benchmark_id: str
    calendar: tuple[str, ...]
    holding_days: int
    frequency: str = "daily"
    periods_per_year: int = 252
    risk_free_rate: float = 0.0
    source_kind: str = "SYNTHETIC"
    stage: str = "HISTORICAL_TEST"

    def __post_init__(self):
        for name in ("dataset_id", "universe_id", "label", "label_id", "benchmark_id", "frequency"):
            if not isinstance(getattr(self, name), str) or not getattr(self, name).strip():
                raise ValueError(name + " must be nonempty")
        if self.stage != "HISTORICAL_TEST":
            raise ValueError("only HISTORICAL_TEST results are eligible")
        if self.source_kind not in {"SYNTHETIC", "REAL_CANDIDATE", "HISTORICAL_REUSE"}:
            raise ValueError("source_kind must be SYNTHETIC, REAL_CANDIDATE or HISTORICAL_REUSE")
        for name in ("holding_days", "periods_per_year"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(name + " must be a positive integer")
        if not math.isfinite(self.risk_free_rate) or self.risk_free_rate <= -1:
            raise ValueError("invalid effective annual risk-free rate")
        dates = _dates(pd.Series(self.calendar))
        if dates.empty or dates.duplicated().any() or not dates.is_monotonic_increasing:
            raise ValueError("calendar must be nonempty, ordered and unique")
        object.__setattr__(self, "calendar", tuple(d.strftime("%Y-%m-%d") for d in dates))


@dataclass(frozen=True)
class MetricValue:
    value: float | None
    status: str
    reason: str = ""


def _metric(value, reason="undefined or insufficient observations"):
    return (MetricValue(float(value), "OK") if pd.notna(value) and math.isfinite(float(value))
            else MetricValue(None, "NOT_COMPUTABLE", reason))


def _dates(values):
    dates = pd.to_datetime(values, errors="raise")
    if dates.isna().any() or dates.dt.tz is not None:
        raise ValueError("dates must be nonmissing timezone-naive session dates")
    if not dates.eq(dates.dt.normalize()).all():
        raise ValueError("dates must be normalized session dates")
    return dates


def _finite(frame, columns, *, missing=False):
    for name in columns:
        if name not in frame:
            raise ValueError("missing column: " + name)
        values = frame[name]
        if (not pd.api.types.is_numeric_dtype(values) or pd.api.types.is_bool_dtype(values)
                or pd.api.types.is_complex_dtype(values)):
            raise ValueError(name + " must be real numeric")
        array = values.to_numpy(dtype=float)
        if np.isinf(array).any() or (not missing and np.isnan(array).any()):
            raise ValueError(name + " contains invalid observations")


@dataclass(frozen=True)
class EvaluationResult:
    """Versioned tables and receipts, serializable without a report dependency."""

    name: str
    kind: str
    context: EvaluationContext
    metrics: Mapping[str, MetricValue]
    tables: Mapping[str, pd.DataFrame]
    receipts: Mapping[str, str]
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self):
        """Return strict JSON-compatible data, preserving undefined values as null."""
        tables = {k: json.loads(v.to_json(orient="table", date_format="iso"))
                  for k, v in self.tables.items()}
        return {"schema_version": 1, "name": self.name, "kind": self.kind,
                "context": asdict(self.context),
                "metrics": {k: asdict(v) for k, v in self.metrics.items()},
                "tables": tables, "receipts": dict(self.receipts),
                "metadata": dict(self.metadata), "evidence": list(EVIDENCE),
                "financial_evidence": False}


