"""Explicit train-fitted mean imputation and population-standard-deviation scaling.

Choose this processor explicitly; do not also apply Ridge's built-in scaling.
Nonfinite values are missing. A feature with no finite training observation is
rejected; constant features use unit scale after centering.
"""

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Sequence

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
