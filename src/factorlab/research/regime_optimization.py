"""Research-only selection on caller-declared windows and full replay paths.

Callbacks receive only a parameter mapping; callers bind validation inputs and
execution costs before selection. Net returns must use one unchanged daily
calendar. No state slicing, calendar filling, or test-payoff selection occurs.
"""
from __future__ import annotations

from dataclasses import dataclass
from itertools import product
from typing import TYPE_CHECKING, Callable, Mapping, Sequence

import numpy as np
import pandas as pd

from factorlab.evaluation.overfitting import SearchEvidence

if TYPE_CHECKING:
    from factorlab.market.regime import FrozenRegimeClassifier

TREND_STATES = ("UP", "DOWN", "RANGE")


@dataclass(frozen=True)
class ParameterMapping:
    trend_mapping: tuple[str, str, str]
    fallback_id: str
    low_risk_multiplier: float = 1.0
    high_risk_multiplier: float = 1.0

    def __post_init__(self):
        object.__setattr__(self, "trend_mapping", tuple(self.trend_mapping))
        if len(self.trend_mapping) != 3 or any(
            not isinstance(value, str) or not value for value in (*self.trend_mapping, self.fallback_id)
        ):
            raise ValueError("three trend candidate IDs and a fallback ID are required")
        if any(not np.isfinite(value) or value < 0 for value in
               (self.low_risk_multiplier, self.high_risk_multiplier)):
            raise ValueError("risk multipliers must be finite and nonnegative")

    def resolve(self, trend_state: str, risk_state: str) -> tuple[str, float]:
        if trend_state not in TREND_STATES or risk_state not in ("LOW", "HIGH"):
            return self.fallback_id, 1.0
        return (self.trend_mapping[TREND_STATES.index(trend_state)],
                self.high_risk_multiplier if risk_state == "HIGH" else self.low_risk_multiplier)


@dataclass(frozen=True)
class ResearchFold:
    fold_id: str
    train_start: pd.Timestamp
    train_end: pd.Timestamp
    validation_start: pd.Timestamp
    validation_end: pd.Timestamp
    test_start: pd.Timestamp
    test_end: pd.Timestamp

    def __post_init__(self):
        if not isinstance(self.fold_id, str) or not self.fold_id:
            raise ValueError("fold_id is required")
        names = ("train_start", "train_end", "validation_start", "validation_end", "test_start", "test_end")
        for name in names:
            value = pd.Timestamp(getattr(self, name))
            if pd.isna(value) or value.tzinfo is None or value.utcoffset().total_seconds() != 0:
                raise ValueError("fold bounds must be explicit UTC timestamps")
            object.__setattr__(self, name, value.tz_convert("UTC"))
        if not (self.train_start < self.train_end <= self.validation_start
                < self.validation_end <= self.test_start < self.test_end):
            raise ValueError("nonempty ordered half-open train/validation/test windows required")


def validate_folds(folds: Sequence[ResearchFold]) -> tuple[ResearchFold, ...]:
    folds = tuple(folds)
    if not folds or len({fold.fold_id for fold in folds}) != len(folds):
        raise ValueError("nonempty uniquely identified folds required")
    ordered = sorted(folds, key=lambda fold: fold.test_start)
    if any(left.test_end > right.test_start for left, right in zip(ordered, ordered[1:])):
        raise ValueError("test windows must be disjoint")
    return folds


@dataclass(frozen=True)
class FrozenFoldPolicy:
    fold: ResearchFold
    classifier: FrozenRegimeClassifier
    fixed_candidate: str
    trend_mapping: tuple[str, str, str]
    high_risk_multiplier: float

    def __post_init__(self):
        mapping = ParameterMapping(self.trend_mapping, self.fixed_candidate, 1.0, self.high_risk_multiplier)
        object.__setattr__(self, "trend_mapping", mapping.trend_mapping)

    @property
    def fold_id(self) -> str:
        return self.fold.fold_id

    def mapping(self, arm: str) -> ParameterMapping:
        if arm not in ("A", "B", "C", "D"):
            raise ValueError("arm must be A, B, C, or D")
        trend = self.trend_mapping if arm in ("B", "D") else (self.fixed_candidate,) * 3
        risk = self.high_risk_multiplier if arm in ("C", "D") else 1.0
        return ParameterMapping(trend, self.fixed_candidate, 1.0, risk)


def parameter_mappings(candidate_ids: Sequence[str], fallback_id: str,
                       state_counts: Mapping[str, int], minimum_state_observations: int
                       ) -> dict[str, ParameterMapping]:
    """Enumerate supported-state assignments, retaining declared identities.

    Support is fixed before enumeration; unsupported states always use fallback.
    IDs encode declared candidate positions rather than deduplicated policies.
    """
    ids = tuple(candidate_ids)
    if not ids or len(set(ids)) != len(ids) or fallback_id not in ids:
        raise ValueError("unique candidates including fallback required")
    if minimum_state_observations < 1 or any(
        state not in state_counts or state_counts[state] < 0 for state in TREND_STATES
    ):
        raise ValueError("nonnegative counts and a positive support threshold required")
    supported = tuple(state_counts[state] >= minimum_state_observations for state in TREND_STATES)
    return {f"mapping_{i:04d}": ParameterMapping(
                tuple(value if support else fallback_id for value, support in zip(values, supported)),
                fallback_id)
            for i, values in enumerate(product(ids, repeat=3))}


@dataclass(frozen=True)
class FrozenSelection:
    selected_id: str
    selected: ParameterMapping
    returns: pd.DataFrame
    search: SearchEvidence


class SelectionError(ValueError):
    """No rankable candidate; complete attempted search evidence is retained."""

    def __init__(self, search: SearchEvidence, returns: pd.DataFrame):
        super().__init__("no valid candidate in declared search")
        self.search = search
        self.returns = returns


def select_candidates(candidates: Mapping[str, ParameterMapping],
                      evaluate: Callable[[ParameterMapping], pd.Series], *,
                      search_id: str, scope: str, window_id: str,
                      source_receipts: Mapping[str, str], min_observations: int = 2
                      ) -> FrozenSelection:
    """Rank full-path mean net daily returns, breaking ties in declared order.

    Callback exceptions and malformed/incomplete returns are failed trials, never
    removed from the ledger or return panel. Series attrs are copied into each
    record's metrics (e.g. turnover/exposure). Missing values are never filled.
    """
    if min_observations < 1:
        raise ValueError("min_observations must be positive")
    records = [{"candidate_id": key, "selectable": True, "status": "UNFINISHED",
                "reason": "evaluation not completed",
                "parameters": {"trend_mapping": mapping.trend_mapping,
                               "fallback_id": mapping.fallback_id,
                               "low_risk_multiplier": mapping.low_risk_multiplier,
                               "high_risk_multiplier": mapping.high_risk_multiplier}}
               for key, mapping in candidates.items()]

    def evidence():
        return SearchEvidence(
            search_id=search_id, scope=scope, return_definition="net daily replay return",
            cost_definition="execution costs included by replay callback", window_id=window_id,
            window_role="VALIDATION", candidates=tuple(dict(record) for record in records),
            source_receipts=dict(source_receipts),
        )

    evidence()  # Validate the predeclared ledger before executing any callback.
    calendar = None
    results = {}
    scores = {}
    for record, (identifier, mapping) in zip(records, candidates.items()):
        try:
            series = evaluate(mapping)
            if not isinstance(series, pd.Series) or not isinstance(series.index, pd.DatetimeIndex):
                raise ValueError("callback must return a datetime-indexed daily Series")
            series = series.copy(deep=True)
            index = series.index
            if (index.hasnans or index.has_duplicates or not index.is_monotonic_increasing
                    or not index.equals(index.normalize())):
                raise ValueError("daily calendar must be unique, ordered, normalized dates")
            if calendar is None:
                calendar = index.copy()
            elif not index.equals(calendar):
                raise ValueError("candidate daily calendar differs from declared replay calendar")
            if (not pd.api.types.is_numeric_dtype(series.dtype)
                    or pd.api.types.is_bool_dtype(series.dtype)
                    or pd.api.types.is_complex_dtype(series.dtype)):
                raise ValueError("real numeric net returns required")
            results[identifier] = series
            record["metrics"] = dict(series.attrs)
            values = series.to_numpy(dtype=float)
            if len(values) < min_observations or not np.isfinite(values).all():
                raise ValueError("insufficient or nonfinite daily returns")
            scores[identifier] = float(values.mean())
            record.update(status="COMPLETED", mean_net_daily_return=scores[identifier])
            record.pop("reason")
        except Exception as exc:
            record.update(status="FAILED", reason=f"{type(exc).__name__}: {exc}")
    panel = pd.DataFrame(index=calendar, columns=list(candidates), dtype=float)
    for identifier, series in results.items():
        panel[identifier] = series
    search = evidence()
    if not scores:
        raise SelectionError(search, panel)
    selected_id = max(scores, key=scores.__getitem__)
    return FrozenSelection(selected_id, candidates[selected_id], panel, search)
