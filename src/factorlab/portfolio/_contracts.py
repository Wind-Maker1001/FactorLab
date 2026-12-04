"""Shared numerical input contracts for portfolio risk and optimization."""
from __future__ import annotations

import hashlib
import json

import numpy as np
import pandas as pd

from factorlab.errors import FactorLabError


class OptimizationError(FactorLabError, ValueError):
    """Failure without a target portfolio; diagnostics retain original constraints."""

    def __init__(self, status: str, message: str, *, diagnostics=None):
        self.status = status
        self.diagnostics = diagnostics or {}
        super().__init__(message)


def _invalid(message):
    raise OptimizationError("invalid_input", message)


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False,
                                     separators=(",", ":")).encode()).hexdigest()


def _labels(index):
    return not index.has_duplicates and all(isinstance(x, str) and x for x in index)


def _vector(series, names, label):
    if not isinstance(series, pd.Series) or not _labels(series.index) or set(series.index) != set(names):
        _invalid(f"{label} requires exactly the unique symbols")
    try:
        result = series.reindex(names).to_numpy(dtype=float)
    except (ValueError, TypeError):
        _invalid(f"{label} must be numeric")
    if not np.isfinite(result).all():
        _invalid(f"{label} must be finite")
    return result


def _timestamp(value):
    try:
        timestamp = pd.Timestamp(value)
        if pd.isna(timestamp):
            _invalid("timestamp must not be missing")
        return timestamp.tz_localize("UTC") if timestamp.tzinfo is None else timestamp.tz_convert("UTC")
    except (TypeError, ValueError) as exc:
        raise OptimizationError("invalid_input", "invalid timestamp") from exc
