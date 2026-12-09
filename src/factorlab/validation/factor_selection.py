"""Pinned, deterministic factor selection on one already-purged Train window.

This module does not split data, fit models, or inspect Validation/Test. RankIC
and daily pair correlations use the existing FactorLab evaluation kernels.
"""

from dataclasses import asdict, dataclass
import math
import re
import time
from itertools import combinations

import numpy as np
import pandas as pd

from factorlab.dataset.identity import frame_hash, json_hash
from factorlab.factors.expression_contracts import DiscoveryError, ErrorCode
from factorlab.factors.registry_v2 import FactorRef, FactorRegistrySnapshot
from factorlab.metrics.factor import _daily_ic, _summarise_ic
from factorlab.metrics._factor_arrays import _PreparedFactors


@dataclass(frozen=True)
class RedundancyConfig:
    development_start: str = "2023-07-03"
    development_end: str = "2023-12-15"
    minimum_cross_section: int = 20
    minimum_evaluation_dates: int = 60
    minimum_pair_coverage: float = 0.8
    redundancy_threshold: float = 0.98
    max_diagnostic_records: int = 500000

    def __post_init__(self):
        for name in ("development_start", "development_end"):
            value = getattr(self, name)
            if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
                raise DiscoveryError(ErrorCode.INVALID_PARAMETER, "ISO date required: " + name)
            try:
                pd.Timestamp(value)
            except ValueError as exc:
                raise DiscoveryError(ErrorCode.INVALID_PARAMETER, name) from exc
        if self.development_start > self.development_end:
            raise DiscoveryError(ErrorCode.INVALID_PARAMETER, "development dates reversed")
        value = self.max_diagnostic_records
        if type(value) is not int or not 1 <= value <= 500000:
            raise DiscoveryError(ErrorCode.INVALID_PARAMETER, "invalid bounded max_diagnostic_records")
        for name in ("minimum_cross_section", "minimum_evaluation_dates"):
            if type(getattr(self, name)) is not int or getattr(self, name) < 1:
                raise DiscoveryError(ErrorCode.INVALID_PARAMETER, name)
        for name in ("minimum_pair_coverage", "redundancy_threshold"):
            value = getattr(self, name)
            if (isinstance(value, bool) or not isinstance(value, (float, int))
                    or not math.isfinite(value) or not 0 < value <= 1):
                raise DiscoveryError(ErrorCode.INVALID_PARAMETER, name)


def _shift_scale(values, finite):
    """Subtract a finite anchor before scaling to retain tiny variations."""
    first = finite.argmax(axis=0)
    anchor = values[first, np.arange(values.shape[1])]
    anchor = np.where(finite.any(axis=0), anchor, 0)
    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
        shifted = values - anchor
        overflow = ((~np.isfinite(shifted)) & finite).any(axis=0)
        if overflow.any():
            original_scale = np.max(np.where(finite, np.abs(values), 0), axis=0)
            original_scale[original_scale == 0] = 1
            shifted[:, overflow] = (
                values[:, overflow] / original_scale[overflow]
                - anchor[overflow] / original_scale[overflow]
            )
        scale = np.max(np.where(finite, np.abs(shifted), 0), axis=0)
        scale[scale == 0] = 1
        return np.where(finite, shifted / scale, 0)


def _paired_pearson(left, right):
    pair = np.column_stack((left, right))
    scaled = _shift_scale(pair, np.ones(pair.shape, dtype=bool))
    centered = scaled - scaled.mean(axis=0)
    x, y = centered[:, 0], centered[:, 1]
    denominator = np.sqrt(np.dot(x, x)) * np.sqrt(np.dot(y, y))
    return (
        float(np.clip(np.dot(x, y) / denominator, -1, 1)) if denominator > 0 else np.nan
    )


def diagnose_redundancy(
    frame, candidates, originals, config=RedundancyConfig(), deadline=None, *, summary_only=False
):
    names = list(candidates) + list(originals)
    if len(names) != len(set(names)) or not set(["date", "symbol"] + names).issubset(
        frame
    ):
        raise DiscoveryError(
            ErrorCode.INVALID_INPUT, "unique redundancy fields required"
        )
    if frame.duplicated(["date", "symbol"]).any():
        raise DiscoveryError(ErrorCode.INVALID_INPUT, "duplicate redundancy keys")
    local = frame.loc[
        frame["date"].between(
            pd.Timestamp(config.development_start), pd.Timestamp(config.development_end)
        )
    ]
    pairs = [
        (i, j) for i, j in combinations(range(len(names)), 2) if i < len(candidates)
    ]
    count = len(pairs)
    left = np.array([i for i, _ in pairs], dtype=int)
    right = np.array([j for _, j in pairs], dtype=int)
    # Summary-only callers retain O(factors**2) evidence, without daily rows.
    if not summary_only and local["date"].nunique() * count > config.max_diagnostic_records:
        raise DiscoveryError(
            ErrorCode.BUDGET_EXCEEDED, "redundancy diagnostic record limit"
        )
    valid_dates = np.zeros(count, dtype=int)
    total_pairs = np.zeros(count, dtype=int)
    signed = np.zeros(count)
    absolute = np.zeros(count)
    coverage_sum = np.zeros(count)
    identical = np.ones(count, dtype=bool)
    daily_rows = []
    for date, cross in local.groupby("date", sort=True):
        if deadline is not None and time.perf_counter() >= deadline:
            raise DiscoveryError(ErrorCode.BUDGET_EXCEEDED, "redundancy runtime budget")
        values = cross[names].to_numpy(dtype=float)
        finite = np.isfinite(values)
        scaled = _shift_scale(values, finite)
        mask = finite.astype(float)
        counts = mask.sum(axis=0)
        means = scaled.sum(axis=0) / np.where(counts > 0, counts, 1)
        scaled = np.where(finite, scaled - means, 0)
        n = mask.T @ mask
        sums = scaled.T @ mask
        squares = (scaled * scaled).T @ mask
        with np.errstate(invalid="ignore", divide="ignore"):
            covariance = scaled.T @ scaled - sums * sums.T / n
            variance = np.maximum(squares - sums * sums / n, 0)
            corr = covariance / np.sqrt(variance * variance.T)
        corr = np.clip(corr, -1, 1)
        paired = n[left, right].astype(int)
        coverage = paired / len(cross)
        coverage_sum += coverage
        total_pairs += paired
        same = np.empty(count, dtype=bool)
        # Bound temporary comparisons to 64 pairs rather than rows * all pairs.
        for start in range(0, count, 64):
            stop = start + 64
            a, b = left[start:stop], right[start:stop]
            present_a, present_b = finite[:, a], finite[:, b]
            same[start:stop] = np.all(
                (present_a == present_b)
                & (~present_a | (values[:, a] == values[:, b])), axis=0
            )
        identical &= same
        enough = paired >= config.minimum_cross_section
        correlations = np.where(enough, corr[left, right], np.nan)
        # Missing counterpart rows may contain the column's huge extreme,
        # making the paired scaled variation underflow or cancel. Recompute
        # that pair from its own observations rather than invent a verdict.
        unstable = enough & (
            ~np.isfinite(correlations)
            | (variance[left, right] < 1e-12)
            | (variance[right, left] < 1e-12)
        )
        for index in np.flatnonzero(unstable):
            i, j = pairs[index]
            pair_mask = finite[:, i] & finite[:, j]
            correlations[index] = _paired_pearson(values[pair_mask, i], values[pair_mask, j])
        valid = np.isfinite(correlations)
        valid_dates += valid
        signed += np.where(valid, correlations, 0)
        absolute += np.where(valid, np.abs(correlations), 0)
        if not summary_only:
            for index, (i, j) in enumerate(pairs):
                daily_rows.append(
                    {
                        "date": date,
                        "left": names[i],
                        "right": names[j],
                        "observations": int(paired[index]),
                        "pair_coverage": coverage[index],
                        "pearson": correlations[index],
                        "same_values_and_missing_mask": bool(same[index]),
                    }
                )
    dates = local["date"].nunique()
    summary = []
    for index, (i, j) in enumerate(pairs):
        days = int(valid_dates[index])
        coverage = coverage_sum[index] / dates if dates else 0
        enough = (
            days >= config.minimum_evaluation_dates
            and coverage >= config.minimum_pair_coverage
        )
        mean_abs = absolute[index] / days if days else np.nan
        status = "UNDETERMINED"
        if enough:
            if identical[index]:
                status = "NUMERIC_DUPLICATE"
            elif mean_abs >= config.redundancy_threshold:
                status = "HIGHLY_REDUNDANT"
            else:
                status = "NON_REDUNDANT"
        summary.append(
            {
                "left": names[i],
                "right": names[j],
                "comparison": "ORIGINAL14" if j >= len(candidates) else "CANDIDATE",
                "status": status,
                "valid_dates": days,
                "development_dates": int(dates),
                "mean_pair_coverage": coverage,
                "mean_pearson": signed[index] / days if days else np.nan,
                "mean_abs_pearson": mean_abs,
                "paired_observations": int(total_pairs[index]),
                "exact_values_and_missing_mask": bool(identical[index]),
            }
        )
    return pd.DataFrame(summary), pd.DataFrame(daily_rows)



class FactorSelectionError(ValueError):
    """Selection cannot produce the explicitly required minimum evidence."""

    def __init__(self, message, *, quality=None, redundancy=None):
        super().__init__(message)
        self.quality = quality
        self.redundancy = redundancy


@dataclass(frozen=True)
class FactorSelectionConfig:
    k: int = 10
    minimum_selected: int = 1
    shortfall_policy: str = "use_available"
    minimum_coverage: float = 0.8
    maximum_missing_ratio: float = 0.2
    maximum_nonfinite_ratio: float = 0.0
    minimum_observations: int = 100
    minimum_cross_section: int = 20
    minimum_dates: int = 20
    minimum_abs_rank_ic: float = 0.01
    minimum_direction_consistency: float = 0.5
    minimum_pair_coverage: float = 0.8
    redundancy_threshold: float = 0.95
    orient_by_train_ic: bool = True

    def __post_init__(self):
        for name in ("k", "minimum_selected", "minimum_observations",
                     "minimum_cross_section", "minimum_dates"):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                raise FactorSelectionError("Positive integer required: " + name)
        if self.minimum_cross_section < 2 or self.minimum_dates < 2:
            raise FactorSelectionError("At least two cross-section rows and dates required")
        if self.minimum_selected > self.k:
            raise FactorSelectionError("minimum_selected exceeds k")
        for name in ("minimum_coverage", "maximum_missing_ratio", "maximum_nonfinite_ratio",
                     "minimum_abs_rank_ic", "minimum_direction_consistency",
                     "minimum_pair_coverage", "redundancy_threshold"):
            value = getattr(self, name)
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(value) or not 0 <= value <= 1):
                raise FactorSelectionError("Finite ratio in [0, 1] required: " + name)
        if self.minimum_pair_coverage == 0 or self.redundancy_threshold == 0:
            raise FactorSelectionError("Positive pair coverage and redundancy threshold required")
        if self.shortfall_policy not in ("use_available", "error"):
            raise FactorSelectionError("Unknown shortfall_policy")
        if type(self.orient_by_train_ic) is not bool:
            raise FactorSelectionError("orient_by_train_ic must be boolean")


@dataclass(frozen=True)
class FactorSelectionResult:
    feature_names: tuple[str, ...]
    directions: tuple[int, ...]
    quality: pd.DataFrame
    redundancy: pd.DataFrame
    receipt: dict

    def transform(self, frame):
        """Apply Train-frozen signs; models retain their own missing-value rules.

        Nonfinite candidate values are measured before selection. If a caller
        explicitly permits them, selected infinities become missing model inputs.
        """
        result = frame.copy()
        for name, direction in zip(self.feature_names, self.directions):
            result[name] = result[name].replace([np.inf, -np.inf], np.nan) * direction
        return result


@dataclass(frozen=True)
class TrainFactorSelector:
    snapshot: FactorRegistrySnapshot
    factor_refs: tuple[FactorRef, ...]
    config: FactorSelectionConfig = FactorSelectionConfig()

    RULE_VERSION = "TRAIN_FACTOR_SELECTION_V1"

    def __post_init__(self):
        if type(self.snapshot) is not FactorRegistrySnapshot or type(self.config) is not FactorSelectionConfig:
            raise FactorSelectionError("Frozen snapshot and selection config required")
        refs = tuple(self.factor_refs)
        self.snapshot.resolve(refs)
        if not refs:
            raise FactorSelectionError("Nonempty pinned candidate list required")
        # Input list order is not a quality signal. Identity breaks all ties.
        object.__setattr__(self, "factor_refs", tuple(sorted(
            refs, key=lambda r: (r.factor_id, r.version, r.definition_hash))))

    @property
    def feature_names(self):
        return tuple(ref.factor_id for ref in self.factor_refs)

    def select(self, train, *, target_col="EXCESS_RET5", date_col="date", symbol_col="symbol"):
        cfg, names = self.config, self.feature_names
        if len({date_col, symbol_col, target_col, *names}) != len(names) + 3:
            raise FactorSelectionError("Candidate names collide with semantic columns")
        local = train[[date_col, symbol_col, target_col, *names]].rename(
            columns={date_col: "date", symbol_col: "symbol", target_col: "__target"}).copy()
        local = local.sort_values(["date", "symbol"]).reset_index(drop=True)
        if local.empty or local.duplicated(["date", "symbol"]).any():
            raise FactorSelectionError("Nonempty unique Train keys required")
        input_hash = frame_hash(local)
        rows, representatives, equivalents = [], [], {}

        def root_hash(ref):
            definition = self.snapshot.get(ref.factor_id, ref.version)
            return (root_hash(definition.dependencies[0]) if definition.kind == "alias"
                    else definition.definition_hash)

        for ref in self.factor_refs:
            name = ref.factor_id
            raw = local[name].to_numpy(dtype=float, na_value=np.nan)
            finite = np.isfinite(raw)
            row = {**asdict(ref), "coverage": float(finite.mean()),
                   "missing_ratio": float(np.isnan(raw).mean()),
                   "nonfinite_ratio": float(np.isinf(raw).mean()),
                   "valid_observations": int(finite.sum()), "reason": "",
                   "selected_order": None, "direction": None}
            equivalent = equivalents.get(root_hash(ref))
            if equivalent is not None:
                same = np.array_equal(raw, local[equivalent].to_numpy(dtype=float), equal_nan=True)
                row.update(reason="duplicate_definition_or_alias" if same else "identity_value_conflict",
                           compared_with=equivalent)
            else:
                equivalents[root_hash(ref)] = name
                representatives.append(name)
            rows.append(row)

        # Evaluate each distinct pinned definition once. Invalid values remain
        # missing evidence and never become zero RankIC observations.
        local[list(names)] = local[list(names)].replace([np.inf, -np.inf], np.nan)
        workspace = _PreparedFactors.create(local, representatives, "__target")
        daily = _daily_ic(workspace if workspace is not None else local, representatives,
                          "__target", cfg.minimum_cross_section, "ALL")
        summary = _summarise_ic(daily).set_index("factor")
        for row in rows:
            if row["reason"] == "identity_value_conflict":
                row.update(rank_ic_mean=np.nan, rank_ic_std=np.nan, rank_icir=np.nan,
                           valid_dates=0, valid_cross_sections=0, direction_consistency=np.nan,
                           evaluated_as=None, paired_label_observations=0)
                continue
            evaluated = row.get("compared_with", row["factor_id"])
            stats = summary.loc[evaluated]
            valid = daily.loc[daily.factor.eq(evaluated), "RankIC"].dropna()
            mean = float(stats["RankIC Mean"])
            sign = -1 if mean < 0 else 1
            consistency = float((valid * sign > 0).mean()) if len(valid) else np.nan
            row.update(rank_ic_mean=mean, rank_ic_std=float(stats["RankIC Std"]),
                       rank_icir=float(stats["RankICIR"]), valid_dates=int(len(valid)),
                       valid_cross_sections=int(len(valid)),
                       direction_consistency=consistency, evaluated_as=evaluated)
            row["paired_label_observations"] = int(daily.loc[
                daily.factor.eq(evaluated), "observations"].sum())
            failures = []
            if row["reason"]:
                continue
            for failed, reason in (
                (row["coverage"] < cfg.minimum_coverage, "coverage"),
                (row["missing_ratio"] > cfg.maximum_missing_ratio, "missing_ratio"),
                (row["nonfinite_ratio"] > cfg.maximum_nonfinite_ratio, "nonfinite_ratio"),
                (row["valid_observations"] < cfg.minimum_observations, "observations"),
                (row["paired_label_observations"] < cfg.minimum_observations, "paired_label_observations"),
                (len(valid) < cfg.minimum_dates, "insufficient_valid_dates"),
                (not np.isfinite(mean) or not np.isfinite(row["rank_ic_std"]), "undefined_rank_ic"),
                (np.isfinite(mean) and abs(mean) < cfg.minimum_abs_rank_ic, "weak_rank_ic"),
                (not np.isfinite(consistency) or consistency < cfg.minimum_direction_consistency,
                 "unstable_direction"),
            ):
                if failed:
                    failures.append(reason)
            row["reason"] = ";".join(failures)

        qualified = sorted((r for r in rows if not r["reason"]), key=lambda r: (
            -abs(r["rank_ic_mean"]), -r["direction_consistency"], -r["coverage"],
            r["factor_id"], r["version"], r["definition_hash"]))
        qualified_names = [r["factor_id"] for r in qualified]
        pairs = pd.DataFrame()
        if len(qualified) > 1:
            diagnostic_config = RedundancyConfig(
                development_start=local.date.min().date().isoformat(),
                development_end=local.date.max().date().isoformat(),
                minimum_cross_section=cfg.minimum_cross_section,
                minimum_evaluation_dates=cfg.minimum_dates,
                minimum_pair_coverage=cfg.minimum_pair_coverage,
                redundancy_threshold=cfg.redundancy_threshold)
            pairs, _ = diagnose_redundancy(local, qualified_names, [], diagnostic_config,
                                           summary_only=True)
        lookup = {frozenset((r["left"], r["right"])): r for r in pairs.to_dict("records")}
        retained = []
        # Determine an independent qualified pool before Top-K. Insufficient
        # correlation evidence rejects the lower-ranked member conservatively.
        for row in qualified:
            name = row["factor_id"]
            for other in retained:
                pair = lookup[frozenset((name, other["factor_id"]))]
                if pair["status"] != "NON_REDUNDANT":
                    row.update(reason=pair["status"].lower(), compared_with=other["factor_id"])
                    break
            if not row["reason"]:
                retained.append(row)
        selected = retained[:cfg.k]
        for row in retained[cfg.k:]:
            row["reason"] = "outside_top_k"
        for order, row in enumerate(selected):
            row.update(reason="selected", selected_order=order,
                       direction=(-1 if row["rank_ic_mean"] < 0 else 1)
                       if cfg.orient_by_train_ic else 1)
        required = cfg.k if cfg.shortfall_policy == "error" else cfg.minimum_selected
        if len(selected) < required:
            reasons = {r["factor_id"]: r["reason"] for r in rows}
            raise FactorSelectionError("Only %d eligible factors; require %d: %s" % (
                len(selected), required, reasons), quality=pd.DataFrame(rows), redundancy=pairs)
        chosen = tuple(r["factor_id"] for r in selected)
        directions = tuple(r["direction"] for r in selected)
        quality = pd.DataFrame(rows)
        receipt = {
            "rule_version": self.RULE_VERSION, "parameters": asdict(cfg),
            "snapshot_hash": self.snapshot.snapshot_hash,
            "candidate_refs": [asdict(r) for r in self.factor_refs],
            "selected_refs": [asdict(next(r for r in self.factor_refs if r.factor_id == n)) for n in chosen],
            "selected_features": list(chosen), "directions": dict(zip(chosen, directions)),
            "selection_train_sha256": input_hash,
            "quality_sha256": frame_hash(quality), "redundancy_sha256": frame_hash(pairs),
            "eligible_count": len(retained), "selected_count": len(chosen),
            "shortfall": len(chosen) < cfg.k,
        }
        receipt["selection_hash"] = json_hash(receipt)
        return FactorSelectionResult(chosen, directions, quality, pairs, receipt)
