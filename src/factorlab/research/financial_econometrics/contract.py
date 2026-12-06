"""Observation eligibility and JSON-safe econometric results."""
from __future__ import annotations
from dataclasses import asdict, dataclass, field
from typing import Any, Mapping
import numpy as np
import pandas as pd

@dataclass(frozen=True)
class EconometricDesign:
    y: str
    x: tuple[str, ...]
    calendar: tuple[str, ...]
    identity: Mapping[str, str]
    units: Mapping[str, str]
    currency: str
    time: str = "time"
    entity: str = "entity"
    availability: Mapping[str, str] = field(default_factory=dict)
    purpose: str = "association"
    decision_time: str | None = None
    weights: str | None = None
    windows: Mapping[str, Any] = field(default_factory=dict)
    missing_reasons: Mapping[str, str] = field(default_factory=dict)
    beta_provenance: Mapping[str, Any] = field(default_factory=dict)
    point_in_time: str = "unverified"
    outcome_available_at: str | None = None
    estimation_as_of: str | None = None

    def __post_init__(self):
        if not self.x or len(set(self.x)) != len(self.x) or self.y in self.x or "const" in self.x:
            raise ValueError("distinct outcome and regressors required; const is reserved")
        if self.purpose not in {"association", "prediction"}:
            raise ValueError("purpose must be association or prediction")
        if not self.identity or not self.currency or any(v not in self.units for v in (self.y, *self.x)):
            raise ValueError("identity, currency and variable units required")
        calendar = pd.DatetimeIndex(pd.to_datetime(self.calendar, utc=True))
        if calendar.empty or calendar.hasnans or not calendar.is_unique or not calendar.is_monotonic_increasing:
            raise ValueError("calendar must be unique and increasing")
        if set(self.availability) - set(self.x):
            raise ValueError("availability keys must identify regressors")
        if self.purpose == "prediction" and (not self.decision_time or set(self.x) - self.availability.keys()):
            raise ValueError("prediction requires decision time and availability for every regressor")


def clean_json(value):
    if isinstance(value, dict):
        return {str(k): clean_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, np.ndarray)):
        return [clean_json(v) for v in value]
    if isinstance(value, (pd.Timestamp, np.datetime64)):
        return pd.Timestamp(value).isoformat()
    if isinstance(value, np.generic):
        return clean_json(value.item())
    if isinstance(value, float) and not np.isfinite(value):
        return None
    return value


def failure_result(method, reason, *, sample=None, design=None):
    return clean_json({"schema_version": 1, "method": method, "status": "FAILED", "failures": [reason],
        "coefficients": {}, "covariance": None, "sample": sample or {},
        "design": asdict(design) if design else None, "absorbed": [], "inference_eligible": False})


def prepare_sample(data, design):
    columns = [design.time, design.y, *design.x, *design.availability.values()]
    if design.weights:
        columns.append(design.weights)
    if design.decision_time:
        columns.append(design.decision_time)
    if design.outcome_available_at:
        columns.append(design.outcome_available_at)
    if design.estimation_as_of and not design.outcome_available_at:
        raise ValueError('estimation cutoff requires outcome availability')
    absent = set(columns) - set(data.columns)
    if absent:
        raise ValueError("missing columns: " + ", ".join(sorted(absent)))
    frame = data.copy()
    frame[design.time] = pd.to_datetime(frame[design.time], utc=True)
    calendar = pd.DatetimeIndex(pd.to_datetime(design.calendar, utc=True))
    if frame[design.time].isna().any() or not frame[design.time].isin(calendar).all():
        raise ValueError("observations must belong to declared calendar")
    keys = [design.time] + ([design.entity] if design.entity in frame else [])
    if frame.duplicated(keys).any():
        raise ValueError("duplicate observation identity")
    reasons = [[] for _ in range(len(frame))]
    def exclude(mask, reason):
        for i in np.flatnonzero(np.asarray(mask)):
            reasons[i].append(reason)
    for name in (design.y, *design.x):
        values = pd.to_numeric(frame[name], errors="raise").to_numpy(dtype=float, na_value=np.nan)
        exclude(~np.isfinite(values), design.missing_reasons.get(name, "missing_or_nonfinite:" + name))
        frame[name] = values
    if design.entity in frame:
        exclude(frame[design.entity].isna(), "missing_entity")
    if design.weights:
        values = pd.to_numeric(frame[design.weights], errors="raise").to_numpy(dtype=float, na_value=np.nan)
        exclude(~np.isfinite(values) | (values <= 0), "invalid_weight")
        frame[design.weights] = values
    for name, column in design.availability.items():
        available = pd.to_datetime(frame[column], utc=True)
        exclude(available.isna(), "missing_availability:" + name)
        if design.decision_time:
            decision = pd.to_datetime(frame[design.decision_time], utc=True)
            exclude(decision.isna() | (available > decision), "unavailable_at_decision:" + name)
    if design.outcome_available_at:
        known = pd.to_datetime(frame[design.outcome_available_at], utc=True)
        exclude(known.isna(), 'missing_outcome_availability')
        if design.estimation_as_of:
            cutoff = pd.Timestamp(design.estimation_as_of)
            if cutoff.tzinfo is None or pd.isna(cutoff):
                raise ValueError('estimation cutoff must be timezone aware')
            exclude(known > cutoff, 'outcome_not_mature_at_estimation')
            for column in design.availability.values():
                exclude(pd.to_datetime(frame[column], utc=True) > cutoff, 'regressor_not_known_at_estimation')
    accepted = np.array([not r for r in reasons], dtype=bool)
    exclusions = [{"row": i, "time": frame.iloc[i][design.time], "reasons": r} for i, r in enumerate(reasons) if r]
    sample = {"input_rows": len(frame), "observations": int(accepted.sum()), "calendar_slots": len(calendar), "exclusions": exclusions}
    return frame.loc[accepted].sort_values(keys), clean_json(sample)


def calendar_lag(data, design, column, *, periods=1):
    """Lag a value by declared calendar slots independently within each entity."""
    if type(periods) is not int or periods < 1:
        raise ValueError("periods must be a positive integer")
    frame = data.copy()
    frame[design.time] = pd.to_datetime(frame[design.time], utc=True)
    calendar = pd.DatetimeIndex(pd.to_datetime(design.calendar, utc=True))
    keys = ([design.entity] if design.entity in frame else []) + [design.time]
    if frame.duplicated(keys).any() or not frame[design.time].isin(calendar).all():
        raise ValueError("lag input requires unique declared-calendar identities")
    source = frame.set_index(keys)[column]
    query = frame[keys].copy()
    positions = calendar.get_indexer(frame[design.time]) - periods
    query[design.time] = [calendar[i] if i >= 0 else pd.NaT for i in positions]
    index = pd.MultiIndex.from_frame(query) if len(keys) > 1 else pd.DatetimeIndex(query[design.time])
    return pd.Series(source.reindex(index).to_numpy(), index=data.index, name=column + "_lag" + str(periods))


def result_from_fit(method, fit, names, design, sample, *, absorbed=(), eligible=True, reasons=()):
    params = np.asarray(fit.params)
    ci = np.asarray(fit.conf_int()) if eligible else None
    coefficients = {name: {"estimate": params[i], "standard_error": np.asarray(fit.bse)[i] if eligible else None,
        "p_value": np.asarray(fit.pvalues)[i] if eligible else None,
        "ci_lower": ci[i, 0] if eligible else None, "ci_upper": ci[i, 1] if eligible else None,
        "economic_scale": {"outcome_unit": design.units[design.y], "regressor_unit": design.units.get(name, "1")}}
        for i, name in enumerate(names)}
    return clean_json({"schema_version": 1, "method": method, "status": "OK" if eligible else "INFERENCE_SUPPRESSED",
        "coefficients": coefficients, "covariance": np.asarray(fit.cov_params()) if eligible else None,
        "coefficient_order": list(names), "sample": sample, "design": asdict(design), "absorbed": list(absorbed),
        "inference_eligible": eligible, "qualification_reasons": list(reasons), "failures": []})
