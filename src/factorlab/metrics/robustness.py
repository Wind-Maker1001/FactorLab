"""Evaluation-only uncertainty for already-produced historical test scores.

The observational unit is a market trading day, not a stock-day. Missing days
stay on the supplied benchmark calendar. No model is fitted, ranked, selected,
or rescored here. Bartlett HAC and moving-block bootstrap need weak-dependence
and stability assumptions; they do not turn an unverified dataset into research.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import math
from typing import Any, Dict, Sequence

import numpy as np
import pandas as pd
from pandas.api.types import is_bool_dtype, is_complex_dtype, is_float_dtype, is_numeric_dtype
from scipy.stats import norm


MODEL_NAMES = ("factor_score", "ridge", "lightgbm", "xgboost")
INFERENCE_METRICS = ("prediction_rank_ic", "prediction_ic", "top_bottom_spread")
PRIMARY_FAMILY_SIZE = 3


from factorlab.config.inference import RobustnessError, RobustnessOptions


@dataclass(frozen=True)
class RobustnessEvaluation:
    daily: pd.DataFrame
    summary: pd.DataFrame
    audit: pd.DataFrame
    protocol: Dict[str, Any]
    evidence: Dict[str, str]


def hac_mean_se(values, lag=20, *, segments=None):
    """Bartlett SE on consecutive supplied trading slots, retaining NaN slots.

    The caller supplies the complete trading calendar, not natural-day spacing.
    Adjacent changes in ``segments`` separate independent time series. Fewer
    than two observations return None; constant observations return zero.
    """
    if isinstance(lag, (bool, np.bool_)) or not isinstance(lag, (int, np.integer)) or lag < 0:
        raise RobustnessError("lag must be a nonnegative integer")
    if len(values) == 0:
        return None
    x = _real_values(values, "values")
    observed = np.isfinite(x)
    count = int(observed.sum())
    if count < 2:
        return None
    residual = np.zeros(len(x))
    residual[observed] = x[observed] - x[observed].mean()
    variance_sum, _ = _hac_variance_sum(residual, lag, segments)
    return math.sqrt(max(variance_sum, 0.0)) / count


def _hac_variance_sum(residual, lags, segments):
    base = float(residual @ residual)
    if not math.isfinite(base):
        raise RobustnessError("non-finite arithmetic in the HAC covariance")
    boundaries = None
    if segments is not None:
        labels = np.asarray(segments)
        if labels.shape != residual.shape:
            raise RobustnessError("segments must label every calendar slot")
        boundaries = np.r_[0, np.cumsum(labels[1:] != labels[:-1])]
    variance_sum = base
    for lag in range(1, min(lags, len(residual) - 1) + 1):
        products = residual[lag:] * residual[:-lag]
        if boundaries is not None:
            products = products[boundaries[lag:] == boundaries[:-lag]]
        variance_sum += 2.0 * (1.0 - lag / (lags + 1.0)) * float(products.sum())
    if not math.isfinite(variance_sum):
        raise RobustnessError("non-finite arithmetic in the HAC covariance")
    tolerance = np.finfo(float).eps * base * (2 * lags + 1) * 16
    if variance_sum < -tolerance:
        raise RobustnessError("Bartlett HAC covariance is not positive semidefinite")
    return variance_sum, tolerance


def inference_protocol(options: RobustnessOptions) -> Dict[str, Any]:
    """Fixed hypothesis family; this is not a model-selection policy."""
    if not isinstance(options, RobustnessOptions):
        raise RobustnessError("options must be RobustnessOptions")
    return {
        "schema_version": 1,
        "stage": "HISTORICAL_TEST",
        "unit": "market_trading_day",
        "baseline": "factor_score",
        "models": list(MODEL_NAMES),
        "metrics": list(INFERENCE_METRICS),
        "primary_metric": "prediction_rank_ic",
        "primary_scope": "OVERALL",
        "primary_contrast": "PAIRED_MINUS_BASELINE",
        "primary_family_size": PRIMARY_FAMILY_SIZE,
        "alternative": "two_sided",
        "adjustment": "holm_fixed_family",
        "hac_kernel": "bartlett",
        "hac_finite_sample_correction": False,
        "bootstrap": "non_circular_overlapping_moving_blocks_percentile",
        "bootstrap_min_valid_fraction": 0.95,
        "missing_policy": "preserve_calendar_slots_no_imputation",
        "automatic_model_selection": False,
        "options": asdict(options),
    }


def _real_values(values: Any, name: str) -> np.ndarray:
    try:
        series = pd.Series(values)
    except (ValueError, TypeError) as exc:
        raise RobustnessError("%s must be a one-dimensional numeric sequence" % name) from exc
    if (not is_numeric_dtype(series.dtype) or is_bool_dtype(series.dtype)
            or is_complex_dtype(series.dtype)):
        raise RobustnessError("%s must be real numeric values, with NaN allowed" % name)
    array = series.to_numpy(dtype=float, na_value=np.nan)
    if np.isinf(array).any():
        raise RobustnessError("%s must not contain infinity" % name)
    return array


def holm_adjust(p_values: Sequence[float], family_size: int = PRIMARY_FAMILY_SIZE) -> np.ndarray:
    """Holm adjusted p-values without shrinking a family when tests are missing."""
    p = _real_values(p_values, "p_values")
    if (isinstance(family_size, (bool, np.bool_))
            or not isinstance(family_size, (int, np.integer)) or family_size < len(p)):
        raise RobustnessError("family_size must be an integer at least the number of tests")
    valid = np.flatnonzero(np.isfinite(p))
    if ((p[valid] < 0) | (p[valid] > 1)).any():
        raise RobustnessError("p_values must be between zero and one")
    order = valid[np.argsort(p[valid], kind="stable")]
    adjusted = np.full(len(p), np.nan)
    adjusted[order] = np.minimum(1.0, np.maximum.accumulate(
        p[order] * (family_size - np.arange(len(order)))
    ))
    return adjusted


def _child_seed(seed: int, identity: str) -> int:
    digest = hashlib.sha256((str(seed) + "\n" + identity).encode("utf-8")).digest()
    return int.from_bytes(digest[:4], byteorder="big")


def block_starts(total, block, segments=None):
    """Non-circular starts that never cross a declared contiguous segment."""
    starts = np.arange(max(0, total - block + 1))
    if segments is not None:
        labels = np.asarray(segments)
        if labels.shape != (total,):
            raise RobustnessError("segments must label every calendar slot")
        boundaries = np.r_[0, np.cumsum(labels[1:] != labels[:-1])]
        starts = starts[boundaries[starts] == boundaries[starts + block - 1]]
    return starts


def _bootstrap_means(values: np.ndarray, options: RobustnessOptions, seed: int, segments=None) -> np.ndarray:
    """Sample whole calendar blocks, including missing slots, without wrapping."""
    total = len(values)
    block = options.bootstrap_block_days
    rng = np.random.default_rng(seed)
    blocks = int(math.ceil(total / block))
    offsets = np.arange(block)
    means = np.full(options.bootstrap_repetitions, np.nan)
    eligible = block_starts(total, block, segments)
    if not len(eligible):
        return means
    for first in range(0, len(means), 128):
        count = min(128, len(means) - first)
        starts = rng.choice(eligible, size=(count, blocks))
        indices = (starts[:, :, None] + offsets).reshape(count, -1)[:, :total]
        samples = values[indices]
        observed = np.isfinite(samples)
        denominators = observed.sum(axis=1)
        numerators = np.where(observed, samples, 0.0).sum(axis=1)
        np.divide(numerators, denominators, out=means[first:first + count], where=denominators > 0)
    return means


def bootstrap_uncertainty(
    values, statistic, *, method="stationary_bootstrap", mean_block_length=20.0,
    block_size=20, repetitions=2000, batch_size=128, random_seed=42,
    confidence_level=0.95, identity="statistic",
):
    """Percentile CI for a scalar statistic of consecutive historical slots.

    ``statistic`` receives one (time,) or (time, assets) sample. Columns use
    shared time indices. NaN slots are preserved, not dropped or imputed;
    the statistic must explicitly define its missing/degenerate-data policy
    and return NaN for an undefined replicate. At least 95% of replicates
    must be finite, matching ``mean_uncertainty``. This is historical sampling
    uncertainty, not a CI for a Monte Carlo risk-scenario quantile.
    """
    from factorlab.metrics.resampling import stationary_indices

    raw = np.asarray(values)
    if raw.ndim not in (1, 2) or not len(raw) or (raw.ndim == 2 and not raw.shape[1]):
        raise RobustnessError("values must be nonempty historical slots or aligned columns")
    array = (_real_values(raw, "values") if raw.ndim == 1 else
             np.column_stack([_real_values(raw[:, i], "values") for i in range(raw.shape[1])]))
    if method not in {"stationary_bootstrap", "moving_block_bootstrap", "iid_bootstrap"}:
        raise RobustnessError("unknown bootstrap method")
    for name, value in (("repetitions", repetitions), ("batch_size", batch_size), ("block_size", block_size)):
        if type(value) is not int or value < 1:
            raise RobustnessError(name + " must be a positive integer")
    if repetitions < 100:
        raise RobustnessError("repetitions must be at least 100")
    if type(random_seed) is not int or not 0 <= random_seed < 2**32:
        raise RobustnessError("random_seed must fit an unsigned 32-bit integer")
    if (isinstance(confidence_level, (bool, np.bool_))
            or not isinstance(confidence_level, (int, float)) or not 0 < confidence_level < 1):
        raise RobustnessError("confidence_level must be an interior probability")
    if not isinstance(identity, str) or not identity or not callable(statistic):
        raise RobustnessError("a nonempty identity and callable statistic are required")
    if method == "moving_block_bootstrap" and block_size > len(array):
        raise RobustnessError("history is shorter than block_size")
    seed = _child_seed(random_seed, identity)
    rng = np.random.default_rng(seed)
    estimates = np.empty(repetitions)
    slots = len(array)
    for first in range(0, repetitions, batch_size):
        count = min(batch_size, repetitions - first)
        if method in {"stationary_bootstrap", "iid_bootstrap"}:
            indices = stationary_indices(slots, slots, count,
                mean_block_length=1.0 if method == "iid_bootstrap" else mean_block_length,
                seed=seed, first_path=first).T
        else:
            blocks = math.ceil(slots / block_size)
            starts = rng.integers(slots - block_size + 1, size=(count, blocks))
            indices = (starts[:, :, None] + np.arange(block_size)).reshape(count, -1)[:, :slots]
        for i, index in enumerate(indices):
            estimates[first + i] = statistic(array[index])
    valid = estimates[np.isfinite(estimates)]
    point = float(statistic(array))
    result = {"estimate": point, "bootstrap_status": "INSUFFICIENT_VALID_REPLICATES",
        "bootstrap_valid_repetitions": len(valid), "bootstrap_repetitions": repetitions,
        "bootstrap_ci_lower": np.nan, "bootstrap_ci_upper": np.nan,
        "bootstrap_seed": seed, "method": method, "confidence_level": confidence_level,
        "mean_block_length": float(mean_block_length) if method == "stationary_bootstrap" else None,
        "block_size": block_size if method == "moving_block_bootstrap" else None,
        "missing_policy": "preserve_calendar_slots_statistic_defined"}
    if len(valid) >= math.ceil(repetitions * 0.95):
        tail = (1.0 - confidence_level) / 2.0
        lower, upper = np.quantile(valid, [tail, 1.0 - tail], method="linear")
        result.update(bootstrap_status="OK", bootstrap_ci_lower=float(lower), bootstrap_ci_upper=float(upper))
    return result


def mean_uncertainty(
    values: Sequence[float], *, signal_dates: int, options: RobustnessOptions,
    identity: str = "mean", segments=None,
) -> Dict[str, Any]:
    """Mean, HAC normal CI/p-value and percentile block-bootstrap CI.

    ``values`` occupies consecutive benchmark trading-day slots, with NaN for
    missing metrics or excluded subgroup days. ``signal_dates`` is the count
    of scheduled signal dates belonging to this scope, not all calendar slots.
    Zero residual contribution for an absent observation is a sandwich score,
    NOT an imputed zero IC/return. Inference is conditional on observed coverage.
    """
    if not isinstance(options, RobustnessOptions):
        raise RobustnessError("options must be RobustnessOptions")
    array = _real_values(values, "values")
    if (isinstance(signal_dates, (bool, np.bool_))
            or not isinstance(signal_dates, (int, np.integer))
            or not 0 <= signal_dates <= len(array)):
        raise RobustnessError("signal_dates must be an integer within calendar slots")
    if not isinstance(identity, str) or not identity:
        raise RobustnessError("identity must be a nonempty string")
    observed = np.isfinite(array)
    count = int(observed.sum())
    if count > signal_dates:
        raise RobustnessError("valid observations exceed scheduled signal_dates")
    mean = float(array[observed].mean()) if count else np.nan
    if count and not math.isfinite(mean):
        raise RobustnessError("non-finite arithmetic in the sample mean")
    coverage = count / signal_dates if signal_dates else np.nan
    seed = _child_seed(options.random_seed, identity)
    result = {
        "calendar_slots": len(array), "signal_dates": int(signal_dates),
        "valid_dates": count, "missing_metric_dates": int(signal_dates) - count,
        "coverage": coverage, "mean": mean, "status": "OK",
        "hac_standard_error": np.nan, "hac_statistic": np.nan,
        "hac_p_value": np.nan, "hac_ci_lower": np.nan, "hac_ci_upper": np.nan,
        "bootstrap_status": "NOT_RUN", "bootstrap_valid_repetitions": 0,
        "bootstrap_ci_lower": np.nan, "bootstrap_ci_upper": np.nan,
        "bootstrap_seed": seed,
    }
    if count < options.min_valid_days:
        result["status"] = "INSUFFICIENT_DATES"
        return result
    if coverage < options.min_coverage:
        result["status"] = "INSUFFICIENT_COVERAGE"
        return result
    residual = np.zeros(len(array))
    residual[observed] = array[observed] - mean
    base = float(residual @ residual)
    if not math.isfinite(base):
        raise RobustnessError("non-finite arithmetic in the HAC covariance")
    if base == 0.0 or np.ptp(array[observed]) == 0.0:
        result["status"] = "DEGENERATE_VARIANCE"
        return result
    variance_sum, tolerance = _hac_variance_sum(residual, options.hac_lags, segments)
    if variance_sum <= tolerance:
        result["status"] = "DEGENERATE_VARIANCE"
        return result
    se = math.sqrt(variance_sum) / count
    statistic = mean / se
    if not math.isfinite(statistic):
        raise RobustnessError("non-finite arithmetic in the HAC statistic")
    # isf avoids rounding (1 + confidence) / 2 to one near confidence=1.
    critical = float(norm.isf((1.0 - options.confidence_level) / 2.0))
    result.update(
        hac_standard_error=se, hac_statistic=statistic,
        hac_p_value=float(2.0 * norm.sf(abs(statistic))),
        hac_ci_lower=mean - critical * se, hac_ci_upper=mean + critical * se,
    )
    bootstrap = _bootstrap_means(array, options, seed, segments)
    valid_bootstrap = bootstrap[np.isfinite(bootstrap)]
    result["bootstrap_valid_repetitions"] = int(len(valid_bootstrap))
    if len(valid_bootstrap) < math.ceil(options.bootstrap_repetitions * 0.95):
        result["bootstrap_status"] = "INSUFFICIENT_VALID_REPLICATES"
    else:
        tail = (1.0 - options.confidence_level) / 2.0
        lower, upper = np.quantile(valid_bootstrap, [tail, 1.0 - tail], method="linear")
        result.update(bootstrap_status="OK", bootstrap_ci_lower=float(lower), bootstrap_ci_upper=float(upper))
    return result


def _dates(values: Any, name: str) -> pd.DatetimeIndex:
    raw = pd.Index(values)
    if is_numeric_dtype(raw.dtype) or is_bool_dtype(raw.dtype):
        raise RobustnessError("%s must contain date-only values" % name)
    try:
        dates = pd.DatetimeIndex(pd.to_datetime(raw, errors="raise"))
        if dates.hasnans or dates.tz is not None or not dates.equals(dates.normalize()):
            raise ValueError("not date-only")
        return dates
    except (ValueError, TypeError, AttributeError) as exc:
        raise RobustnessError("%s must contain complete tz-naive trading dates" % name) from exc


def _frame_hash(frame: pd.DataFrame) -> str:
    return hashlib.sha256(frame.to_csv(
        index=False, date_format="%Y-%m-%d", float_format="%.17g", lineterminator="\n",
    ).encode("utf-8")).hexdigest()


def validate_robustness_evaluation(result: RobustnessEvaluation) -> None:
    """Check a produced result has not changed before reporting; no recomputation."""
    if not isinstance(result, RobustnessEvaluation):
        raise RobustnessError("robustness must be a RobustnessEvaluation")
    try:
        options = RobustnessOptions(**result.protocol["options"])
        if result.protocol != inference_protocol(options):
            raise RobustnessError("unknown inference protocol")
        tables = {"daily": result.daily, "summary": result.summary, "audit": result.audit}
        expected = {
            name + "_sha256": _frame_hash(table) for name, table in tables.items()
            if isinstance(table, pd.DataFrame) and not table.empty and not table.columns.has_duplicates
        }
        expected["protocol_sha256"] = hashlib.sha256(json.dumps(
            result.protocol, sort_keys=True, separators=(",", ":"),
        ).encode("utf-8")).hexdigest()
        if len(expected) != 4 or expected != result.evidence:
            raise RobustnessError("inference tables/protocol differ from produced evidence")
        primary = result.summary.loc[result.summary["primary_hypothesis"]]
        if (len(primary) != PRIMARY_FAMILY_SIZE or set(primary["model_name"]) != set(MODEL_NAMES[1:])
                or not primary["scope"].eq("OVERALL").all()
                or not primary["metric"].eq("prediction_rank_ic").all()
                or not primary["contrast"].eq("PAIRED_MINUS_BASELINE").all()):
            raise RobustnessError("inference primary family differs from fixed protocol")
    except RobustnessError:
        raise
    except Exception as exc:
        raise RobustnessError("invalid produced inference evidence: %s" % exc) from exc


def evaluate_model_robustness(
    daily: pd.DataFrame, calendar: pd.DatetimeIndex,
    options: RobustnessOptions = RobustnessOptions(),
) -> RobustnessEvaluation:
    """Compare the four fixed models on identical historical test dates only.

    Calendar ownership/authenticity must be established by the caller. The
    evaluator validates alignment, not the historical source. It never infers
    trading days from business-day frequencies or a compacted score sequence.
    Only the three OVERALL RankIC deltas constitute the primary Holm family;
    other metrics/scopes and all individual CIs are exploratory/unadjusted.
    """
    if not isinstance(options, RobustnessOptions):
        raise RobustnessError("options must be RobustnessOptions")
    if not isinstance(daily, pd.DataFrame) or daily.columns.has_duplicates or daily.empty:
        raise RobustnessError("daily must be a nonempty DataFrame with unique columns")
    required = {"date", "fold", "stage", "model_name", *INFERENCE_METRICS}
    if not required.issubset(daily):
        raise RobustnessError("daily is missing columns: %s" % sorted(required.difference(daily)))
    grid = _dates(calendar, "calendar")
    if grid.empty or grid.has_duplicates or not grid.is_monotonic_increasing:
        raise RobustnessError("calendar must be nonempty, unique and increasing")
    fields = ["date", "fold", "stage", "model_name"]
    if "regime" in daily:
        fields.append("regime")
    frame = daily.loc[:, fields + list(INFERENCE_METRICS)].copy()
    frame["date"] = _dates(frame["date"], "daily.date")
    if not frame["date"].isin(grid).all():
        raise RobustnessError("daily dates are absent from the supplied benchmark calendar")
    if frame["stage"].isna().any() or not frame["stage"].eq("HISTORICAL_TEST").all():
        raise RobustnessError("inference accepts HISTORICAL_TEST only; Train/Validation are not independent test")
    if (not frame["model_name"].isin(MODEL_NAMES).all() or set(frame["model_name"]) != set(MODEL_NAMES)):
        raise RobustnessError("daily must contain exactly the four fixed model names")
    if (not is_numeric_dtype(frame["fold"].dtype) or is_bool_dtype(frame["fold"].dtype)
            or is_complex_dtype(frame["fold"].dtype) or frame["fold"].isna().any()
            or not np.isfinite(frame["fold"].to_numpy(dtype=float)).all() or (frame["fold"] < 0).any()
            or (is_float_dtype(frame["fold"].dtype) and frame["fold"].ge(float(2 ** 63)).any())
            or frame["fold"].gt(np.iinfo(np.int64).max).any()
            or not frame["fold"].eq(frame["fold"].astype(int)).all()):
        raise RobustnessError("fold must contain non-negative integers")
    frame["fold"] = frame["fold"].astype("int64")
    if frame.duplicated(["date", "model_name"]).any():
        raise RobustnessError("duplicate model/date keys or overlapping test folds")
    has_regime = "regime" in frame
    if has_regime and not frame["regime"].map(lambda value: isinstance(value, str) and bool(value.strip())).all():
        raise RobustnessError("regime must contain nonempty strings when supplied")
    for metric in INFERENCE_METRICS:
        frame[metric] = _real_values(frame[metric], metric)
        if metric != "top_bottom_spread" and frame[metric].abs().gt(1.0 + 1e-12).any():
            raise RobustnessError("IC values must lie between -1 and one")
    cohort_columns = ["date", "fold"] + (["regime"] if has_regime else [])
    cohorts = {
        model: frame.loc[frame["model_name"].eq(model), cohort_columns].sort_values("date").reset_index(drop=True)
        for model in MODEL_NAMES
    }
    cohort = cohorts[MODEL_NAMES[0]]
    if any(not cohort.equals(cohorts[model]) for model in MODEL_NAMES[1:]):
        raise RobustnessError("models must share identical test date/fold/regime cohorts")
    frame = frame.sort_values(["date", "model_name"]).reset_index(drop=True)
    index = pd.DatetimeIndex(cohort["date"])
    scopes = [("OVERALL", "ALL", np.ones(len(cohort), dtype=bool))]
    for scope, values in (
        ("YEAR", index.strftime("%Y")), ("QUARTER", index.to_period("Q").astype(str)),
        ("FOLD", cohort["fold"].astype(str).to_numpy()),
    ):
        for period in sorted(set(values)):
            scopes.append((scope, str(period), np.asarray(values == period)))
    if has_regime:
        for period in sorted(cohort["regime"].unique()):
            scopes.append(("REGIME", period, cohort["regime"].eq(period).to_numpy()))
    rows = []
    audit_rows = []
    for scope, period, mask in scopes:
        dates = index[mask]
        slots = grid[(grid >= dates.min()) & (grid <= dates.max())]
        for metric in INFERENCE_METRICS:
            wide = frame.pivot(index="date", columns="model_name", values=metric)
            wide = wide.reindex(index=slots, columns=list(MODEL_NAMES))
            wide.loc[~wide.index.isin(dates), :] = np.nan
            for contrast, model in (
                [("MODEL_MEAN", name) for name in MODEL_NAMES]
                + [("PAIRED_MINUS_BASELINE", name) for name in MODEL_NAMES[1:]]
            ):
                values = wide[model].to_numpy(dtype=float)
                if contrast == "PAIRED_MINUS_BASELINE":
                    values = values - wide["factor_score"].to_numpy(dtype=float)
                identity = json.dumps([scope, period, metric, contrast, model], separators=(",", ":"))
                estimate = mean_uncertainty(values, signal_dates=len(dates), options=options, identity=identity)
                primary = scope == "OVERALL" and metric == "prediction_rank_ic" and contrast == "PAIRED_MINUS_BASELINE"
                key = {"scope": scope, "period": period, "metric": metric, "contrast": contrast, "model_name": model}
                rows.append({
                    **key, **estimate, "baseline": "factor_score" if contrast == "PAIRED_MINUS_BASELINE" else None,
                    "primary_hypothesis": primary, "holm_adjusted_p_value": np.nan,
                    "holm_reject": None, "confidence_level": options.confidence_level,
                    "hac_lags": options.hac_lags, "bootstrap_block_days": options.bootstrap_block_days,
                    "bootstrap_repetitions": options.bootstrap_repetitions,
                })
                observed_values = pd.DataFrame({"date": slots, "value": values})
                audit_rows.append({
                    **key, "stage": "HISTORICAL_TEST", "selection_usage": "evaluation_only",
                    "start": slots.min(), "end": slots.max(),
                    "calendar_sha256": _frame_hash(pd.DataFrame({"date": slots})),
                    "scope_signal_sha256": _frame_hash(pd.DataFrame({"date": dates})),
                    "observed_metric_sha256": _frame_hash(observed_values),
                    "bootstrap_seed": estimate["bootstrap_seed"],
                    "inference_assumptions": "conditional_observed_coverage_weak_dependence_stability",
                })
    summary = pd.DataFrame(rows)
    primary_rows = summary.index[summary["primary_hypothesis"]]
    adjusted = holm_adjust(summary.loc[primary_rows, "hac_p_value"], PRIMARY_FAMILY_SIZE)
    summary.loc[primary_rows, "holm_adjusted_p_value"] = adjusted
    for row, value in zip(primary_rows, adjusted):
        if np.isfinite(value):
            summary.at[row, "holm_reject"] = bool(value <= 1.0 - options.confidence_level)
    summary["holm_reject"] = summary["holm_reject"].astype("boolean")
    audit = pd.DataFrame(audit_rows)
    protocol = inference_protocol(options)
    evidence = {
        name + "_sha256": _frame_hash(table)
        for name, table in (("daily", frame), ("summary", summary), ("audit", audit))
    }
    evidence["protocol_sha256"] = hashlib.sha256(json.dumps(
        protocol, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")).hexdigest()
    return RobustnessEvaluation(frame, summary, audit, protocol, evidence)


__all__ = [
    "RobustnessError", "RobustnessEvaluation", "RobustnessOptions",
    "evaluate_model_robustness", "holm_adjust", "inference_protocol", "mean_uncertainty",
    "validate_robustness_evaluation",
]


def _sharpe_parts(values):
    observed = np.isfinite(values)
    r = values[observed]
    mean, std = r.mean(), r.std(ddof=0)
    if std == 0:
        # CASH is the declared zero-risk reference, not an estimated ratio.
        if np.count_nonzero(r) == 0:
            return 0., np.zeros(len(r))
        return np.nan, np.full(len(r), np.nan)
    ratio = mean/std*np.sqrt(365)
    influence = np.sqrt(365)*((r-mean)/std-mean*((r-mean)**2-std**2)/(2*std**3))
    return float(ratio), influence



def paired_inference(left, right, *, options, identity, metric):
    """HAC influence-function Sharpe inference and paired moving calendar blocks."""
    if not left.index.equals(right.index):
        raise ValueError('paired calendars differ')
    if left.index.has_duplicates or not left.index.is_monotonic_increasing:
        raise ValueError('paired calendar must be unique and sorted')
    calendar = pd.date_range(left.index.min(), left.index.max(), freq='D')
    x, y = left.reindex(calendar).to_numpy(float), right.reindex(calendar).to_numpy(float)
    jointly_observed = np.isfinite(x) & np.isfinite(y)
    x[~jointly_observed] = np.nan
    y[~jointly_observed] = np.nan
    if metric == 'mean_return':
        return mean_uncertainty(x-y, signal_dates=len(left), options=options, identity=identity)
    if metric != 'sharpe_diff':
        raise ValueError('unknown paired metric')
    sx, ix = _sharpe_parts(x)
    sy, iy = _sharpe_parts(y)
    effect = sx-sy
    values = np.full(len(calendar), np.nan)
    values[jointly_observed] = effect+ix-iy
    result = mean_uncertainty(values, signal_dates=len(left), options=options,
                              identity=identity)
    result['mean'] = effect
    result['estimand'] = 'ANNUALIZED_SHARPE_DIFFERENCE'
    result['cash_ratio_convention'] = 'ZERO_REFERENCE_FOR_IDENTICALLY_ZERO_RETURNS'
    seed = int.from_bytes(hashlib.sha256((str(options.random_seed)+'\n'+identity).encode()).digest()[:4], 'big')
    rng = np.random.default_rng(seed)
    block = options.bootstrap_block_days
    if len(x) < block:
        result.update(bootstrap_status='INSUFFICIENT_CALENDAR', bootstrap_valid_repetitions=0,
                      bootstrap_ci_lower=np.nan, bootstrap_ci_upper=np.nan)
        return result
    offsets = np.arange(block)
    draws = np.full(options.bootstrap_repetitions, np.nan)
    for i in range(len(draws)):
        starts = rng.integers(0, len(x)-block+1, size=math.ceil(len(x)/block))
        indices = (starts[:, None]+offsets).reshape(-1)[:len(x)]
        bx, by = x[indices], y[indices]
        if np.isfinite(bx).sum() >= 2:
            draws[i] = _sharpe_parts(bx)[0]-_sharpe_parts(by)[0]
    valid = draws[np.isfinite(draws)]
    result['bootstrap_valid_repetitions'] = len(valid)
    if len(valid) >= .95*len(draws):
        tail = (1-options.confidence_level)/2
        lo, hi = np.quantile(valid, [tail, 1-tail])
        result.update(bootstrap_status='OK', bootstrap_ci_lower=float(lo), bootstrap_ci_upper=float(hi))
    else:
        result.update(bootstrap_status='INSUFFICIENT_VALID_REPETITIONS',
                      bootstrap_ci_lower=np.nan, bootstrap_ci_upper=np.nan)
    return result



def compare_tracks(tracks, family, options):
    rows = []
    for hypothesis in family:
        case = hypothesis['case']
        left = tracks[(hypothesis['left'], case)]
        right = (pd.Series(0., index=left.index) if hypothesis['right'] == 'cash'
                 else tracks[(hypothesis['right'], case)])
        rows.append(dict(**hypothesis, **paired_inference(left, right, options=options,
            identity=hypothesis['id'], metric=hypothesis['metric'])))
    result = pd.DataFrame(rows)
    result['holm_p_value'] = holm_adjust(result.hac_p_value, family_size=len(family))
    return result

