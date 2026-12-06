"""Explicit train-fitted mean imputation and population-standard-deviation scaling.

Choose this processor explicitly; do not also apply Ridge's built-in scaling.
Nonfinite values are missing. A feature with no finite training observation is
rejected; constant features use unit scale after centering.
"""

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Iterable, Sequence

from factorlab.dataset.sampling import InputBatch

import numpy as np
import pandas as pd

from factorlab.dataset.identity import (
    IDENTITY_ATTR, check_identity, frame_hash, json_hash, seal,
)
from factorlab.errors import SchemaError


_KEYS = ["date", "symbol"]
_SCHEMA = "FACTORLAB_TRAIN_PREPROCESSOR_V1"


def _keys(frame):
    keys = frame.loc[:, _KEYS].copy()
    keys["date"] = pd.to_datetime(keys["date"], errors="raise")
    if keys.empty or keys.isna().any().any() or keys.duplicated().any():
        raise SchemaError("Explicit nonempty, unique, nonmissing training keys required")
    return keys


def _dataset_hash(frame):
    identity = frame.attrs.get(IDENTITY_ATTR)
    check_identity(identity)
    return identity["identity_hash"]


@dataclass(frozen=True)
class TrainFittedPreprocessor:
    """Immutable fitted state; transform never estimates or updates statistics.

    Fit receives the full pinned dataset and an explicit (date, symbol) training
    key table. Both the decision cutoff and inclusive mature-label boundary are
    explicit timestamps. Training dates must precede the decision cutoff, and
    exit_date must not exceed the mature-label boundary or decision cutoff.
    Statistics use only finite observations in each selected training column.
    """

    features: tuple[str, ...]
    means: tuple[float, ...]
    scales: tuple[float, ...]
    dataset_identity_hash: str
    training_key_hash: str
    decision_cutoff: str
    mature_label_boundary: str

    @classmethod
    def fit(cls, dataset: pd.DataFrame, *, role: str,
            training_keys: pd.DataFrame, features: Sequence[str],
            decision_cutoff, mature_label_boundary):
        if role != "train":
            raise SchemaError("Preprocessor fit requires role=train")
        names = tuple(features)
        if not names or len(set(names)) != len(names) or any(
                not isinstance(name, str) for name in names):
            raise SchemaError("Explicit unique ordered features required")
        dataset_hash = _dataset_hash(dataset)
        keys = _keys(training_keys)
        dataset_keys = _keys(dataset)
        cutoff, boundary = pd.Timestamp(decision_cutoff), pd.Timestamp(mature_label_boundary)
        if pd.isna(cutoff) or pd.isna(boundary) or boundary > cutoff:
            raise SchemaError("Mature-label boundary must not exceed decision cutoff")
        source = dataset.copy()
        source["date"] = dataset_keys["date"]
        selected = keys.merge(source, on=_KEYS, how="left", validate="one_to_one", indicator=True)
        if not selected["_merge"].eq("both").all():
            raise SchemaError("Training keys must belong to the pinned dataset")
        exits = pd.to_datetime(selected["exit_date"], errors="raise")
        if (not selected["date"].lt(cutoff).all() or exits.isna().any()
                or not exits.le(boundary).all()
                or not exits.ge(selected["date"]).all()):
            raise SchemaError("Training decisions/labels violate cutoff or maturity boundary")
        values = selected.loc[:, names].to_numpy(dtype=float)
        finite = np.isfinite(values)
        if not finite.any(axis=0).all():
            raise SchemaError("All-missing training features are rejected")
        means = np.array([column[mask].mean() for column, mask in zip(values.T, finite.T)])
        scales = np.array([column[mask].std(ddof=0) for column, mask in zip(values.T, finite.T)])
        if not np.isfinite(means).all() or not np.isfinite(scales).all():
            raise SchemaError("Training statistics must be finite")
        scales[scales == 0] = 1.0
        return cls(names, tuple(means.tolist()), tuple(scales.tolist()), dataset_hash,
                   frame_hash(keys), cutoff.isoformat(), boundary.isoformat())

    def transform(self, dataset: pd.DataFrame) -> pd.DataFrame:
        """Return only the fitted feature columns, in their original fit order."""
        if _dataset_hash(dataset) != self.dataset_identity_hash:
            raise SchemaError("Preprocessor dataset identity mismatch")
        return self.transform_inference(dataset, expected_state_hash=self.state_hash)

    def transform_inference(self, dataset: pd.DataFrame, *, expected_state_hash: str) -> pd.DataFrame:
        """Apply frozen statistics to separately versioned inference features.

        The caller binds the new source and feature definition independently;
        new rows must not impersonate the original fitting dataset identity.
        """
        if expected_state_hash != self.state_hash:
            raise SchemaError("Frozen preprocessing identity mismatch")
        values = dataset.loc[:, self.features].to_numpy(dtype=float, copy=True)
        values = np.where(np.isfinite(values), values, np.asarray(self.means))
        values = (values - np.asarray(self.means)) / np.asarray(self.scales)
        result = pd.DataFrame(values, columns=self.features, index=dataset.index)
        result.attrs = dataset.attrs.copy()
        return result

    def to_state(self) -> dict:
        """Return a detached JSON-compatible, checksummed state."""
        return seal({
            "schema": _SCHEMA,
            "features": list(self.features), "means": list(self.means),
            "scales": list(self.scales),
            "dataset_identity_hash": self.dataset_identity_hash,
            "training_key_hash": self.training_key_hash,
            "decision_cutoff": self.decision_cutoff,
            "mature_label_boundary": self.mature_label_boundary,
            "missing_policy": "FINITE_MEAN_REJECT_ALL_MISSING",
            "scale_policy": "FINITE_POPULATION_STD_CONSTANT_UNIT",
        })

    @property
    def state_hash(self) -> str:
        return json_hash(check_identity(self.to_state()))

    def save(self, path) -> None:
        Path(path).write_text(json.dumps(self.to_state(), allow_nan=False, sort_keys=True),
                              encoding="utf-8")

    @classmethod
    def from_state(cls, state: dict, *, expected_dataset_identity_hash: str,
                   expected_training_key_hash: str):
        payload = check_identity(state)
        if payload.get("schema") != _SCHEMA:
            raise SchemaError("Unknown preprocessing state schema")
        if (payload.get("dataset_identity_hash") != expected_dataset_identity_hash
                or payload.get("training_key_hash") != expected_training_key_hash):
            raise SchemaError("Preprocessor dataset/training key identity mismatch")
        processor = cls(tuple(payload["features"]), tuple(payload["means"]),
                        tuple(payload["scales"]), payload["dataset_identity_hash"],
                        payload["training_key_hash"], payload["decision_cutoff"],
                        payload["mature_label_boundary"])
        if (not processor.features or len(set(processor.features)) != len(processor.features)
                or len(processor.means) != len(processor.features)
                or len(processor.scales) != len(processor.features)
                or not np.isfinite(processor.means).all()
                or not np.isfinite(processor.scales).all()
                or not (np.asarray(processor.scales) > 0).all()
                or processor.to_state() != state):
            raise SchemaError("Invalid preprocessing state")
        return processor

    @classmethod
    def load(cls, path, *, expected_dataset_identity_hash: str,
             expected_training_key_hash: str):
        return cls.from_state(json.loads(Path(path).read_text(encoding="utf-8")),
                              expected_dataset_identity_hash=expected_dataset_identity_hash,
                              expected_training_key_hash=expected_training_key_hash)


_SEQUENCE_SCHEMA = "FACTORLAB_SEQUENCE_PREPROCESSOR_V1"
_SEQUENCE_STRATEGY = "UNIQUE_LEGAL_HISTORY_DATE_SYMBOL_FEATURE_EQUAL_WEIGHT"


def _sequence_names(features):
    names = tuple(features)
    if not names or len(set(names)) != len(names) or any(
            not isinstance(name, str) or not name for name in names):
        raise SchemaError("Explicit unique ordered features required")
    return names


def _sequence_mask(batch, count):
    if (batch.values.ndim != 3 or batch.values.shape[-1] != count
            or batch.mask.shape != batch.values.shape or batch.mask.dtype != np.bool_
            or batch.history_dates.shape != batch.values.shape[:2]
            or len(batch.keys) != len(batch.values)):
        raise SchemaError("Sequence batch requires aligned [B,T,F] values and masks")
    dates = np.asarray(batch.history_dates, dtype="datetime64[ns]")
    endpoints = pd.DatetimeIndex(batch.keys.get_level_values("date")).to_numpy()
    legal = ~np.isnat(dates) & (dates <= endpoints[:, None])
    if (batch.mask & (~legal[:, :, None] | ~np.isfinite(batch.values))).any():
        raise SchemaError("Mask-true sequence observations must be finite legal history")
    return batch.mask


def _sequence_statistics(batches, names, expected_keys=None):
    # Retain one scalar per unique legal observation, never expanded windows.
    observations = [dict() for _ in names]
    seen = set()
    for batch in batches:
        if batch.role != "train":
            raise SchemaError("Preprocessor fit requires role=train")
        mask = _sequence_mask(batch, len(names))
        for row, key in enumerate(batch.keys):
            key = (pd.Timestamp(key[0]), key[1])
            if expected_keys is not None and key not in expected_keys:
                raise SchemaError("Batch keys must belong to explicit training keys")
            seen.add(key)
            for step, feature in zip(*np.nonzero(mask[row])):
                coordinate = (pd.Timestamp(batch.history_dates[row, step]), key[1])
                value = float(batch.values[row, step, feature])
                previous = observations[feature].setdefault(coordinate, value)
                if previous != value:
                    raise SchemaError("Conflicting duplicate sequence observation")
    if expected_keys is not None and seen != expected_keys:
        raise SchemaError("Batches must cover all explicit training keys")
    means, scales = [], []
    for feature in observations:
        if not feature:
            raise SchemaError("All-missing training features are rejected")
        values = np.asarray([feature[key] for key in sorted(feature)], dtype=float)
        means.append(float(values.mean()))
        scale = float(values.std(ddof=0))
        scales.append(scale if scale else 1.0)
    if not np.isfinite(means).all() or not np.isfinite(scales).all():
        raise SchemaError("Training statistics must be finite")
    return tuple(means), tuple(scales)


@dataclass(frozen=True)
class SequenceFittedPreprocessor(TrainFittedPreprocessor):
    """Equal-weight unique legal history statistics, followed by mask channels.

    Transform returns a separate [B,T,2F] array; InputBatch metadata and arrays
    remain untouched. Local fit_batch has no governed provenance and cannot save.
    """

    @classmethod
    def fit(cls, batches: Iterable[InputBatch], *, dataset_identity: dict,
            training_keys: pd.DataFrame, features: Sequence[str],
            decision_cutoff, mature_label_boundary):
        check_identity(dataset_identity)
        names = _sequence_names(features)
        keys = _keys(training_keys)
        cutoff = pd.Timestamp(decision_cutoff)
        boundary = pd.Timestamp(mature_label_boundary)
        exits = pd.to_datetime(training_keys["exit_date"], errors="raise")
        if (pd.isna(cutoff) or pd.isna(boundary) or boundary > cutoff
                or not keys["date"].lt(cutoff).all() or exits.isna().any()
                or not exits.le(boundary).all()
                or not (exits.to_numpy() >= keys["date"].to_numpy()).all()):
            raise SchemaError("Training decisions/labels violate cutoff or maturity boundary")
        expected = set(keys.itertuples(index=False, name=None))
        means, scales = _sequence_statistics(batches, names, expected)
        return cls(names, means, scales, dataset_identity["identity_hash"],
                   frame_hash(keys), cutoff.isoformat(), boundary.isoformat())

    @classmethod
    def fit_batch(cls, batch: InputBatch, *, features: Sequence[str]):
        """Fit local statistics without claiming dataset or label provenance."""
        names = _sequence_names(features)
        means, scales = _sequence_statistics((batch,), names)
        return cls(names, means, scales, "", "", "", "")

    def transform_batch(self, batch: InputBatch) -> np.ndarray:
        """Standardize observed occurrences; missing occurrences stay zero."""
        mask = _sequence_mask(batch, len(self.features))
        values = np.zeros(batch.values.shape, dtype=float)
        np.subtract(batch.values, np.asarray(self.means), out=values, where=mask)
        values /= np.asarray(self.scales)
        return np.concatenate((values, mask.astype(float)), axis=-1)

    def transform(self, batch: InputBatch, *, dataset_identity: dict) -> np.ndarray:
        check_identity(dataset_identity)
        if dataset_identity["identity_hash"] != self.dataset_identity_hash:
            raise SchemaError("Preprocessor dataset identity mismatch")
        return self.transform_batch(batch)

    def to_state(self) -> dict:
        if not self.dataset_identity_hash:
            raise SchemaError("Local sequence statistics have no governed state")
        payload = check_identity(super().to_state())
        payload.update(schema=_SEQUENCE_SCHEMA, aggregation_policy=_SEQUENCE_STRATEGY,
                       missing_policy="MASK_FALSE_ZERO_NO_FILL_APPEND_MASK")
        return seal(payload)

    @classmethod
    def from_state(cls, state: dict, *, expected_dataset_identity_hash: str,
                   expected_training_key_hash: str):
        payload = check_identity(state)
        if payload.get("schema") != _SEQUENCE_SCHEMA:
            raise SchemaError("Unknown sequence preprocessing state schema")
        if (payload.get("dataset_identity_hash") != expected_dataset_identity_hash
                or payload.get("training_key_hash") != expected_training_key_hash):
            raise SchemaError("Preprocessor dataset/training key identity mismatch")
        processor = cls(tuple(payload["features"]), tuple(payload["means"]),
                        tuple(payload["scales"]), payload["dataset_identity_hash"],
                        payload["training_key_hash"], payload["decision_cutoff"],
                        payload["mature_label_boundary"])
        _sequence_names(processor.features)
        if (len(processor.means) != len(processor.features)
                or len(processor.scales) != len(processor.features)
                or not np.isfinite(processor.means).all()
                or not np.isfinite(processor.scales).all()
                or not (np.asarray(processor.scales) > 0).all()
                or processor.to_state() != state):
            raise SchemaError("Invalid sequence preprocessing state")
        return processor
