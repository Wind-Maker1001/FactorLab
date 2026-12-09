"""Selection-bias diagnostics on complete, explicitly scoped return samples.

Sharpes and trial-Sharpe variances are per observation unless an annualization
argument explicitly says otherwise. PSR uses ddof=1 volatility and biased central
population moments (Pearson kurtosis, not excess kurtosis). These moments differ
at finite T from moments standardized by the sample standard deviation.
"""
from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations, islice
import math
from typing import Any, Callable, Sequence

import numpy as np
from scipy.special import digamma
from scipy.stats import norm, rankdata

from factorlab.metrics.risk import sharpe_ratio


@dataclass(frozen=True)
class ScalarResult:
    value: float | None
    status: str = "ok"
    reason: str | None = None


@dataclass(frozen=True)
class SharpeSummary:
    n_obs: int
    sharpe: float | None
    annualized_sharpe: float | None
    skewness: float | None
    kurtosis: float | None
    status: str = "ok"
    reason: str | None = None


@dataclass(frozen=True)
class HaircutResult:
    raw_p_value: float | None
    adjusted_p_value: float | None
    adjusted_sharpe: float | None
    haircut_fraction: float | None
    status: str = "ok"
    reason: str | None = None


@dataclass(frozen=True)
class CSCVSplit:
    in_sample_blocks: tuple[int, ...]
    selected_candidates: tuple[int, ...]
    logits: tuple[float, ...]
    overfit_weight: float | None
    status: str = "ok"
    reason: str | None = None


@dataclass(frozen=True)
class CSCVResult:
    pbo: float | None
    status: str
    reason: str | None
    total_splits: int
    computed_splits: int
    degenerate_splits: int
    splits: tuple[CSCVSplit, ...]


def _positive(value: float, name: str, minimum: float = 0.0) -> None:
    if isinstance(value, (bool, np.bool_)) or not np.isfinite(value) or value <= minimum:
        raise ValueError(f"{name} must be finite and greater than {minimum}")


def _count(value: int, name: str, minimum: int = 1) -> None:
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, np.integer)) or value < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum}")


def _trial_count(value: float) -> None:
    _positive(value, "trial_count")
    if value < 1:
        raise ValueError("trial_count must be >= 1")


def _vector(values: Sequence[float]) -> np.ndarray:
    array = np.asarray(values)
    if array.ndim != 1 or array.dtype.kind not in "iuf":
        raise ValueError("returns must be a real one-dimensional sequence")
    return array.astype(float)


def sharpe_summary(returns: Sequence[float], periods_per_year: int = 252,
                   risk_free_rate: float = 0.0) -> SharpeSummary:
    """Summarize the entire calendar; missing observations are never removed."""
    _count(periods_per_year, "periods_per_year")
    if not np.isfinite(risk_free_rate) or risk_free_rate <= -1:
        raise ValueError("risk_free_rate must be finite and greater than -1")
    values = _vector(returns)
    n = len(values)
    reason = "non_finite_returns" if not np.isfinite(values).all() else "insufficient_history" if n < 3 else None
    if reason:
        return SharpeSummary(n, None, None, None, None, "not_computable", reason)
    centered = values - values.mean()
    m2 = float(np.mean(centered ** 2))
    if m2 == 0:
        return SharpeSummary(n, None, None, None, None, "not_computable", "zero_variance")
    annualized = sharpe_ratio(values, risk_free_rate, periods_per_year)
    return SharpeSummary(n, annualized / math.sqrt(periods_per_year), annualized,
                         float(np.mean(centered ** 3) / m2 ** 1.5),
                         float(np.mean(centered ** 4) / m2 ** 2))


def _sampling_variance(summary: SharpeSummary) -> float:
    sr = summary.sharpe
    return 1 - summary.skewness * sr + (summary.kurtosis - 1) * sr * sr / 4


def probabilistic_sharpe_ratio(returns: Sequence[float], benchmark_sharpe: float = 0.0,
                               periods_per_year: int = 252,
                               risk_free_rate: float = 0.0) -> ScalarResult:
    """One-sided PSR against a per-observation benchmark (IID asymptotic formula)."""
    if not np.isfinite(benchmark_sharpe):
        raise ValueError("benchmark_sharpe must be finite")
    summary = sharpe_summary(returns, periods_per_year, risk_free_rate)
    return probabilistic_sharpe_ratio_from_summary(summary, benchmark_sharpe)


def probabilistic_sharpe_ratio_from_summary(summary: SharpeSummary,
                                           benchmark_sharpe: float = 0.0) -> ScalarResult:
    """PSR from declared per-observation Sharpe and central-moment estimates."""
    if not np.isfinite(benchmark_sharpe):
        raise ValueError("benchmark_sharpe must be finite")
    if summary.status != "ok":
        return ScalarResult(None, summary.status, summary.reason)
    _count(summary.n_obs, "n_obs", 3)
    if not all(np.isfinite(v) for v in (summary.sharpe, summary.skewness, summary.kurtosis)):
        raise ValueError("summary moments must be finite")
    variance = _sampling_variance(summary)
    if variance <= 0:
        return ScalarResult(None, "not_computable", "nonpositive_sharpe_sampling_variance")
    z = (summary.sharpe - benchmark_sharpe) * math.sqrt((summary.n_obs - 1) / variance)
    return ScalarResult(float(norm.cdf(z)))


def expected_maximum_sharpe(trial_count: float, trial_sharpe_variance: float) -> ScalarResult:
    """Euler-constant Gaussian expected-maximum approximation used by DSR.

    Trial Sharpes are centered at zero. Variance is across trial estimators, not
    the return variance or the sampling variance silently inferred from T.
    """
    _trial_count(trial_count)
    if not np.isfinite(trial_sharpe_variance) or trial_sharpe_variance < 0:
        raise ValueError("trial_sharpe_variance must be finite and nonnegative")
    if trial_count == 1 or trial_sharpe_variance == 0:
        return ScalarResult(0.0)
    gamma = float(np.euler_gamma)
    estimate = ((1 - gamma) * norm.isf(1 / trial_count)
                + gamma * norm.isf(1 / (trial_count * math.e)))
    # The asymptotic interpolation is negative very close to N=1; an expected
    # maximum of centered normals cannot be negative. Fractional N is a heuristic.
    if estimate < 0:
        return ScalarResult(None, "not_computable", "expected_max_approximation_outside_domain")
    return ScalarResult(float(math.sqrt(trial_sharpe_variance) * estimate))


def deflated_sharpe_ratio(returns: Sequence[float], *, trial_count: float,
                          trial_sharpe_variance: float, periods_per_year: int = 252,
                          risk_free_rate: float = 0.0) -> ScalarResult:
    """PSR deflated by an explicitly supplied trial count and trial variance."""
    summary = sharpe_summary(returns, periods_per_year, risk_free_rate)
    return deflated_sharpe_ratio_from_summary(summary, trial_count=trial_count,
                                             trial_sharpe_variance=trial_sharpe_variance)


def deflated_sharpe_ratio_from_summary(summary: SharpeSummary, *, trial_count: float,
                                      trial_sharpe_variance: float) -> ScalarResult:
    """DSR from summary moments; trial variance remains per-observation explicit."""
    benchmark = expected_maximum_sharpe(trial_count, trial_sharpe_variance)
    if benchmark.status != "ok":
        return benchmark
    return probabilistic_sharpe_ratio_from_summary(summary, benchmark.value)


def minimum_track_record_length(returns: Sequence[float], benchmark_sharpe: float = 0.0,
                                confidence: float = 0.95, periods_per_year: int = 252,
                                risk_free_rate: float = 0.0) -> ScalarResult:
    """MinTRL = 1 + V(SR) [Phi^-1(confidence)/(SR-SR*)]^2, in observations.

    This is the continuous plug-in requirement, not a rounded integer count.
    """
    if not np.isfinite(confidence) or not .5 < confidence < 1:
        raise ValueError("confidence must lie strictly between 0.5 and 1")
    if not np.isfinite(benchmark_sharpe):
        raise ValueError("benchmark_sharpe must be finite")
    summary = sharpe_summary(returns, periods_per_year, risk_free_rate)
    if summary.status != "ok":
        return ScalarResult(None, summary.status, summary.reason)
    if summary.sharpe <= benchmark_sharpe:
        return ScalarResult(None, "unreachable", "nonpositive_excess_sharpe")
    variance = _sampling_variance(summary)
    if variance <= 0:
        return ScalarResult(None, "not_computable", "nonpositive_sharpe_sampling_variance")
    return ScalarResult(float(1 + variance * (norm.isf(1 - confidence) / (summary.sharpe - benchmark_sharpe)) ** 2))


def minimum_backtest_length(benchmark_sharpe: float, trial_count: float) -> ScalarResult:
    """MinBTL expected-maximum approximation, in observations.

    Bailey et al. (2014), Theorem 3.1, equation (3.2):
    [E(max of N standard normals) / target per-observation SR]^2.
    Independent Gaussian null trials and SR noise scale 1/sqrt(T) are
    assumed. This is not confidence-based MinTRL. The separate bound
    2 log(N)/SR*^2 is more conservative, not the MinBTL approximation.
    """
    _trial_count(trial_count)
    if not np.isfinite(benchmark_sharpe):
        raise ValueError("benchmark_sharpe must be finite")
    if benchmark_sharpe <= 0:
        return ScalarResult(None, "unreachable", "nonpositive_benchmark_sharpe")
    maximum = expected_maximum_sharpe(trial_count, 1.0)
    if maximum.status != "ok":
        return maximum
    return ScalarResult(float((maximum.value / benchmark_sharpe) ** 2))


def _fdr_adjust(p_values: Sequence[float], family_size: int | None, dependent: bool,
                log_p_values: bool) -> np.ndarray:
    p = _vector(p_values)
    size = len(p) if family_size is None else family_size
    _count(size, "family_size", 0)
    if size < len(p):
        raise ValueError("family_size must retain every supplied member")
    if log_p_values:
        if np.any(p > 0):
            raise ValueError("log p_values must be <= 0 or NaN for missing members")
    elif np.isinf(p).any() or ((p[np.isfinite(p)] < 0) | (p[np.isfinite(p)] > 1)).any():
        raise ValueError("p_values must be in [0,1] or NaN for missing members")
    observed = np.flatnonzero(~np.isnan(p))
    order = observed[np.argsort(p[observed], kind="stable")]
    result = np.full(len(p), np.nan)
    if len(order):
        harmonic = float(digamma(size + 1) + np.euler_gamma) if dependent else 1.0
        factors = size * harmonic / np.arange(1, len(order) + 1)
        adjusted = p[order] + np.log(factors) if log_p_values else p[order] * factors
        ceiling = 0 if log_p_values else 1
        result[order] = np.minimum(ceiling, np.minimum.accumulate(adjusted[::-1])[::-1])
    return result


def bh_adjust(p_values: Sequence[float], family_size: int | None = None, *,
              log_p_values: bool = False) -> np.ndarray:
    """BH adjustment; log_p_values accepts and returns natural-log probabilities."""
    return _fdr_adjust(p_values, family_size, False, log_p_values)


def bhy_adjust(p_values: Sequence[float], family_size: int | None = None, *,
               log_p_values: bool = False) -> np.ndarray:
    """BHY adjustment under arbitrary dependence, with an optional log-probability API.

    Missing members remain NaN and retain the declared family denominator.
    Log probabilities permit stable inversion of extreme normal-test tails.
    """
    return _fdr_adjust(p_values, family_size, True, log_p_values)


def normal_sharpe_haircut(sharpe: float, n_obs: int, trial_count: int,
                          method: str = "bonferroni", periods_per_year: int = 1) -> HaircutResult:
    """Single-statistic upper-bound haircut, not Harvey–Liu simulation.

    z=|annualized SR| sqrt(T/periods_per_year); two-sided p is adjusted
    by N (Bonferroni) or N H_N (BHY rank-one bound). Negative SR keeps
    its sign; the haircut is reduction of magnitude. Zero SR has zero haircut.
    """
    _count(n_obs, "n_obs", 2)
    _count(trial_count, "trial_count")
    _count(periods_per_year, "periods_per_year")
    if not np.isfinite(sharpe):
        raise ValueError("sharpe must be finite")
    if method not in ("bonferroni", "bhy"):
        raise ValueError("method must be bonferroni or bhy")
    z = abs(sharpe) * math.sqrt(n_obs / periods_per_year)
    if trial_count == 1:
        p = float(2 * norm.sf(z))
        return HaircutResult(p, p, float(sharpe), 0.0)
    factor = trial_count * (float(digamma(trial_count + 1) + np.euler_gamma) if method == "bhy" else 1)
    log_adjusted = min(0.0, math.log(2) + float(norm.logsf(z)) + math.log(factor))
    adjusted_p = math.exp(log_adjusted)
    # ndtri_exp maintains the inverse even when the p-value underflows to zero.
    from scipy.special import ndtri_exp
    adjusted_z = -float(ndtri_exp(log_adjusted - math.log(2)))
    adjusted_sr = math.copysign(adjusted_z * math.sqrt(periods_per_year / n_obs), sharpe)
    return HaircutResult(float(2 * norm.sf(z)), adjusted_p, adjusted_sr,
                         0.0 if sharpe == 0 else float(1 - adjusted_z / z))


def _matrix(returns: Sequence[Sequence[float]]) -> np.ndarray:
    values = np.asarray(returns)
    if values.ndim != 2 or values.dtype.kind not in "iuf":
        raise ValueError("returns must be a real time-by-candidate matrix")
    return values.astype(float)


def spectral_participation_rank(returns: Sequence[Sequence[float]]) -> ScalarResult:
    """Correlation-spectrum participation ratio, a heuristic trial sensitivity.

    (sum eigenvalues)^2 / sum eigenvalues^2; duplicate columns remain present.
    """
    values = _matrix(returns)
    if not np.isfinite(values).all():
        return ScalarResult(None, "not_computable", "non_finite_returns")
    if values.shape[0] < 2 or values.shape[1] < 1:
        return ScalarResult(None, "not_computable", "insufficient_history_or_candidates")
    centered = values - values.mean(axis=0)
    sums = np.sum(centered ** 2, axis=0)
    if np.any(sums == 0):
        return ScalarResult(None, "not_computable", "zero_variance_candidate")
    normalized = centered / np.sqrt(sums)
    correlation = normalized.T @ normalized
    return ScalarResult(float(np.clip(values.shape[1] ** 2 / np.sum(correlation ** 2),
                                      1., values.shape[1])))


def cscv_pbo(returns: Sequence[Sequence[float]], partitions: int = 8, batch_size: int = 128,
             retain_splits: bool = True,
             split_callback: Callable[[CSCVSplit], None] | None = None,
             max_splits: int = 1_000_000) -> CSCVResult:
    """Exhaustive complementary CSCV, using contiguous array_split blocks.

    Uneven blocks retain all calendar rows. Every IS-best tie is selected with
    equal weight, and OOS ties receive average ascending ranks. PBO includes
    lambda=0. Any degenerate split makes the full-family PBO unavailable.
    Streaming with retain_splits=False uses O(T*N + S*N + batch_size*S)
    working storage, never time-by-split masks.
    """
    _count(partitions, "partitions", 2)
    _count(batch_size, "batch_size")
    _count(max_splits, "max_splits")
    if partitions % 2:
        raise ValueError("partitions must be even")
    if not isinstance(retain_splits, bool):
        raise ValueError("retain_splits must be boolean")
    values = _matrix(returns)
    t, n = values.shape
    total = math.comb(partitions, partitions // 2)
    if total > max_splits:
        raise ValueError("exhaustive CSCV split count exceeds max_splits")
    reason = ("non_finite_returns" if not np.isfinite(values).all() else
              "insufficient_candidates" if n < 2 else
              "insufficient_history" if t < partitions or t // 2 < 2 else None)
    if reason:
        return CSCVResult(None, "not_computable", reason, total, 0, 0, ())
    # A shared origin preserves exact equality of identical IS observations
    # across columns, including when their OOS means differ.
    origin = float(values.mean())
    shifted = values - origin
    blocks = np.array_split(shifted, partitions)
    counts = np.array([len(block) for block in blocks])
    sums = np.array([block.sum(axis=0) for block in blocks])
    squares = np.array([(block ** 2).sum(axis=0) for block in blocks])
    minima = np.array([block.min(axis=0) for block in blocks])
    maxima = np.array([block.max(axis=0) for block in blocks])
    all_sum, all_square = sums.sum(axis=0), squares.sum(axis=0)
    records = []
    computed = degenerate = 0
    weights = 0.0
    iterator = combinations(range(partitions), partitions // 2)
    while batch := tuple(islice(iterator, batch_size)):
        for selection in batch:
            indices = list(selection)
            ni = int(counts[indices].sum())
            si = sums[indices].sum(axis=0)
            qi = squares[indices].sum(axis=0)
            no, so, qo = t - ni, all_sum - si, all_square - qi
            vi = (qi - si ** 2 / ni) / (ni - 1)
            vo = (qo - so ** 2 / no) / (no - 1)
            outside = [i for i in range(partitions) if i not in selection]
            constant_is = minima[indices].min(axis=0) == maxima[indices].max(axis=0)
            constant_os = minima[outside].min(axis=0) == maxima[outside].max(axis=0)
            if np.any(constant_is | constant_os) or np.any(vi <= 0) or np.any(vo <= 0):
                record = CSCVSplit(selection, (), (), None, "not_computable", "zero_variance_split")
                degenerate += 1
            else:
                is_sr = (origin + si / ni) / np.sqrt(vi)
                os_sr = (origin + so / no) / np.sqrt(vo)
                selected = np.flatnonzero(is_sr == is_sr.max())
                ranks = rankdata(os_sr, method="average")[selected]
                logits = np.log(ranks / (n + 1 - ranks))
                weight = float(np.mean(logits <= 0))
                record = CSCVSplit(selection, tuple(map(int, selected)), tuple(map(float, logits)), weight)
                computed += 1
                weights += weight
            if retain_splits:
                records.append(record)
            if split_callback is not None:
                split_callback(record)
    return CSCVResult(None if degenerate else weights / total,
                      "not_computable" if degenerate else "ok",
                      "degenerate_splits" if degenerate else None,
                      total, computed, degenerate, tuple(records))


def daily_null_deflated_sharpe_ratio(returns: np.ndarray, *, n_trials: int) -> dict[str, Any]:
    """Approximate DSR using daily Sharpe null variance 1/(n-1).

    This is not the empirical cross-trial Sharpe-dispersion estimator in
    metrics.overfitting. Trial count and the null approximation must accompany
    comparisons; annualized Sharpe uses 252 observations/year.
    """
    r = np.asarray(returns, dtype=np.float64)
    n = len(r)
    sr_daily = float(r.mean() / r.std(ddof=1))
    sr_ann = sr_daily * math.sqrt(252.0)
    z = (r - r.mean()) / r.std(ddof=1)
    skew = float(np.mean(z**3))
    kurt = float(np.mean(z**4))
    euler_gamma = 0.5772156649015329
    if n_trials <= 1:
        sr_star_daily = 0.0
    else:
        # Expected max Sharpe under null (in daily units, assuming cross-trial SR variance ~ 1/n)
        sr_std_trials = math.sqrt(1.0 / max(1, n - 1))
        z1 = float(norm.ppf(1.0 - 1.0 / n_trials))
        z2 = float(norm.ppf(1.0 - 1.0 / (n_trials * math.e)))
        sr_star_daily = sr_std_trials * ((1.0 - euler_gamma) * z1 + euler_gamma * z2)
    denom_sq = max(1e-12, 1.0 - skew * sr_daily + 0.25 * (kurt - 1.0) * (sr_daily**2))
    t_stat = (sr_daily - sr_star_daily) * math.sqrt(max(1, n - 1)) / math.sqrt(denom_sq)
    dsr_prob = float(norm.cdf(t_stat))
    return {
        "n_days": n,
        "n_trials": n_trials,
        "sharpe_ann": sr_ann,
        "skewness": skew,
        "kurtosis": kurt,
        "expected_max_null_sr_ann": sr_star_daily * math.sqrt(252.0),
        "dsr_probability": dsr_prob,
        "dsr_convention": "DAILY_SHARPE_NULL_VARIANCE_1_OVER_N_MINUS_1_APPROXIMATION",
        "periods_per_year": 252,
    }

