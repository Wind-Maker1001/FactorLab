"""Common model contract and strict tabular input validation."""

from __future__ import annotations

from abc import ABC, abstractmethod
import os
from dataclasses import dataclass, field, asdict, is_dataclass
from datetime import datetime, timezone
import inspect
import time
from typing import Mapping
from pathlib import Path
import pickle
from typing import Optional, Sequence, Tuple

import numpy as np
import pandas as pd
from pandas.api.types import is_bool_dtype, is_numeric_dtype


class ModelInputError(ValueError):
    """Raised when model inputs violate the research data contract."""


class ModelNotFittedError(RuntimeError):
    """Raised when prediction or export is requested before fitting."""


@dataclass(frozen=True)
class TrainingRequest:
    """One train-only attempt; held-out labels are limited to declared validation.

    Weight normalization belongs to this boundary, not legacy ``fit``. Label
    exits are inclusive maturity bounds; callers provide them for supervised
    governed runs rather than passing Test labels through this interface.
    """

    X: object
    y: object = None
    validation: tuple | None = None
    sample_weight: object = None
    validation_sample_weight: object = None
    early_stopping_rounds: int | None = None
    decision_cutoff: object = None
    mature_label_boundary: object = None
    label_exit_dates: object = None
    validation_label_exit_dates: object = None
    dataset_identity: str | None = None
    feature_identity: tuple = ()
    preprocessing_state: Mapping = field(default_factory=dict)
    preprocessor: object = None
    model_identity: str | None = None
    input_layout: str = "tabular"
    maximum_iterations: int | None = None
    seed: int | None = None
    device: str | None = None
    threads: int | None = None
    batch_size: int | None = None
    loss: str = "mse"
    validation_metric: str = "mse"
    weight_normalization: str = "mean_one"


@dataclass(frozen=True)
class TrainingResult:
    """Observed outcome of an attempt, not a historical activation receipt."""

    status: str
    training_started_at: str
    training_completed_at: str
    available_at: str | None
    elapsed_seconds: float
    decision_cutoff: str | None
    best_iteration: int | None
    losses: Mapping
    resources: Mapping
    failure_reason: str | None = None


def _input_index(X):
    return X.index if isinstance(X, pd.DataFrame) else X.keys


def normalized_sample_weight(weight, X):
    """Validate strict alignment and preserve mean-one objective scale."""
    if weight is None:
        return None
    values = validate_target(weight, pd.DataFrame(index=_input_index(X)))
    if (values < 0).any() or not (values > 0).any():
        raise ModelInputError("Weights must be nonnegative with positive total")
    return values / values.mean()


def _validate_training_boundary(request):
    if request.validation is not None and (not isinstance(request.validation, tuple)
                                           or len(request.validation) != 2):
        raise ModelInputError("Validation must be an (inputs, targets) pair")
    if request.validation is None and request.validation_sample_weight is not None:
        raise ModelInputError("Validation weights require validation")
    if request.input_layout not in {"tabular", "sequence"}:
        raise ModelInputError("Explicit tabular or sequence layout required")
    if request.loss not in {"mse", "binary_log_loss"} or request.validation_metric != request.loss:
        raise ModelInputError("Matching declared mse or binary_log_loss is required")
    if request.weight_normalization != "mean_one":
        raise ModelInputError("Generic training requires mean_one weights")
    for X, role in ((request.X, "train"),
                    (None if request.validation is None else request.validation[0], "validation")):
        if X is not None and not isinstance(X, pd.DataFrame) and X.role != role:
            raise ModelInputError("Training input role mismatch: " + role)
    if request.early_stopping_rounds is not None and (
            type(request.early_stopping_rounds) is not int
            or request.early_stopping_rounds < 1 or request.validation is None):
        raise ModelInputError("Early stopping requires positive patience and validation")
    if request.decision_cutoff is None:
        if request.label_exit_dates is not None or request.mature_label_boundary is not None:
            raise ModelInputError("Label maturity requires a decision cutoff")
        return
    cutoff = pd.Timestamp(request.decision_cutoff)
    boundary = pd.Timestamp(request.mature_label_boundary or cutoff)
    if pd.isna(cutoff) or pd.isna(boundary) or boundary > cutoff:
        raise ModelInputError("Invalid training label maturity boundary")
    for X, exits in ((request.X, request.label_exit_dates),
                     (None if request.validation is None else request.validation[0],
                      request.validation_label_exit_dates)):
        if X is None:
            continue
        index = _input_index(X)
        if isinstance(index, pd.MultiIndex) and "date" in index.names:
            dates = pd.DatetimeIndex(index.get_level_values("date"))
            if not (dates < cutoff).all():
                raise ModelInputError("Training/validation decisions must precede cutoff")
        if exits is not None:
            if isinstance(exits, pd.Series) and not exits.index.equals(index):
                raise ModelInputError("Label exits must align with input keys")
            values = pd.DatetimeIndex(exits)
            if len(values) != len(index) or values.hasnans or not (values <= boundary).all():
                raise ModelInputError("Training/validation labels are not mature")
        elif request.y is not None:
            raise ModelInputError("Governed supervised training requires label exit dates")


class ResearchModel(ABC):
    """Interface implemented by every FactorLab research model.

    ``load`` uses pickle and must only receive artifacts produced by a trusted
    FactorLab run.
    """

    def train(self, request: TrainingRequest) -> TrainingResult:
        """Execute one explicit attempt, preserving legacy ``fit`` semantics."""
        _validate_training_boundary(request)
        if request.loss not in getattr(self, "supported_losses", ("mse",)):
            raise ModelInputError(type(self).__name__ + " does not support " + request.loss)
        for name, value, attributes in (
                ("seed", request.seed, ("random_seed",)),
                ("device", request.device, ("device",)),
                ("threads", request.threads, ("n_jobs",)),
                ("batch_size", request.batch_size, ("batch_size",)),
                ("maximum_iterations", request.maximum_iterations, ("max_epochs", "n_estimators", "max_iter"))):
            if value is not None:
                actual = next((getattr(self, attr) for attr in attributes if hasattr(self, attr)), None)
                if actual != value:
                    raise ModelInputError(name + " must match the constructed model specification")
        options = {}
        if request.preprocessor is not None:
            if "preprocessor" not in inspect.signature(self.fit).parameters:
                raise ModelInputError(type(self).__name__ + " does not support preprocessor")
            if dict(request.preprocessing_state) != request.preprocessor.to_state():
                raise ModelInputError("Executable preprocessor differs from declared state")
            options["preprocessor"] = request.preprocessor
        for name, value in (("sample_weight", normalized_sample_weight(request.sample_weight, request.X)),
                            ("validation", request.validation),
                            ("validation_sample_weight", None if request.validation is None else
                             normalized_sample_weight(request.validation_sample_weight, request.validation[0])),
                            ("early_stopping_rounds", request.early_stopping_rounds)):
            if value is not None:
                if name not in inspect.signature(self.fit).parameters:
                    # Validation can be evaluated after a non-iterative fit.
                    if name == "validation" and request.early_stopping_rounds is None:
                        continue
                    raise ModelInputError(type(self).__name__ + " does not support " + name)
                options[name] = value
        started = datetime.now(timezone.utc).isoformat()
        clock = time.perf_counter()
        cpu = time.process_time()
        try:
            self.fit(request.X, request.y, **options)
        except Exception as error:
            completed = datetime.now(timezone.utc).isoformat()
            self.training_result_ = TrainingResult(
                "failed", started, completed, None, time.perf_counter() - clock,
                None if request.decision_cutoff is None else str(request.decision_cutoff),
                None, {}, {"cpu_seconds": time.process_time() - cpu},
                type(error).__name__ + ": " + str(error))
            raise
        losses = dict(getattr(self, "evals_result_", {}))
        if request.y is not None and not losses:
            for role, X, y, weights in (
                    ("train", request.X, request.y, request.sample_weight),
                    ("validation", None if request.validation is None else request.validation[0],
                     None if request.validation is None else request.validation[1],
                     request.validation_sample_weight)):
                if X is not None:
                    target = validate_target(y, pd.DataFrame(index=_input_index(X)))
                    prediction = self.predict(X).to_numpy()
                    weight = normalized_sample_weight(weights, X)
                    if request.loss == "binary_log_loss":
                        from sklearn.metrics import log_loss
                        value = log_loss(target, prediction, labels=[0, 1], sample_weight=weight)
                    else:
                        value = np.average((prediction - target) ** 2, weights=weight)
                    losses[role] = {request.loss: [float(value)]}
        completed = datetime.now(timezone.utc).isoformat()
        best = getattr(self, "best_iteration_", None)
        self.training_result_ = TrainingResult(
            "succeeded", started, completed, completed, time.perf_counter() - clock,
            None if request.decision_cutoff is None else str(request.decision_cutoff),
            None if best is None else int(best), losses,
            {"cpu_seconds": time.process_time() - cpu,
             "weight_normalization": request.weight_normalization})
        self.training_context_ = {
            "model_identity": request.model_identity,
            "dataset_identity": request.dataset_identity,
            "feature_identity": [asdict(ref) if is_dataclass(ref) else ref for ref in request.feature_identity],
            "max_label_exit": None if request.label_exit_dates is None else str(pd.DatetimeIndex(request.label_exit_dates).max()),
            "selection_used": request.validation is not None and (
                request.early_stopping_rounds is not None or hasattr(self, "best_epoch")),
            "selection_label_exit": None if request.validation_label_exit_dates is None else str(pd.DatetimeIndex(request.validation_label_exit_dates).max()),
            "input_layout": request.input_layout,
            "preprocessing_state": dict(request.preprocessing_state if request.preprocessor is not None
                                        else getattr(self, "fitted_preprocessing_state", request.preprocessing_state)),
            "decision_cutoff": self.training_result_.decision_cutoff,
            "mature_label_boundary": None if request.mature_label_boundary is None else str(request.mature_label_boundary),
            "weight_normalization": request.weight_normalization,
            "loss": request.loss, "validation_metric": request.validation_metric,
            "early_stopping_rounds": request.early_stopping_rounds,
            "validation_usage": ("checkpoint_selection" if request.validation is not None and (
                request.early_stopping_rounds is not None or hasattr(self, "best_epoch")) else "evaluation"),
        }
        return self.training_result_

    @abstractmethod
    def fit(self, X: pd.DataFrame, y: Optional[pd.Series] = None) -> "ResearchModel":
        """Fit the model using training-period observations only."""

    @abstractmethod
    def predict(self, X: pd.DataFrame) -> pd.Series:
        """Return one continuous cross-sectional ranking score per row."""

    def save(self, path: Path) -> None:
        """Atomically persist a fitted model to a single-writer-owned ``path``.

        Concurrent jobs must use distinct destinations (and model directories).
        Atomic replacement protects readers, not competing publishers.
        """

        if not self.is_fitted:
            raise ModelNotFittedError("Cannot save a model before fit")
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(destination.name + ".tmp")
        try:
            with temporary.open("wb") as stream:
                pickle.dump(self, stream, protocol=pickle.HIGHEST_PROTOCOL)
            os.replace(str(temporary), str(destination))
        finally:
            if temporary.exists():
                temporary.unlink()

    @classmethod
    def load(cls, path: Path) -> "ResearchModel":
        """Load a trusted model artifact and enforce the requested class."""

        with Path(path).open("rb") as stream:
            model = pickle.load(stream)
        if not isinstance(model, cls):
            raise TypeError(
                "Model artifact contains %s, expected %s"
                % (type(model).__name__, cls.__name__)
            )
        if not model.is_fitted:
            raise ModelNotFittedError("Loaded model artifact is not fitted")
        return model

    @property
    @abstractmethod
    def is_fitted(self) -> bool:
        """Whether the model contains fitted state."""


def validate_feature_frame(
    X: pd.DataFrame,
    feature_names: Sequence[str],
    *,
    allow_nan: bool,
) -> Tuple[pd.DataFrame, np.ndarray]:
    """Select named numeric features in model order and validate finiteness.

    Extra columns are intentionally ignored so callers may pass a long-form
    dataset containing audit columns. Required features are always selected
    by name, never by their incoming position.
    """

    if not isinstance(X, pd.DataFrame):
        raise ModelInputError("X must be a pandas DataFrame")
    if X.empty:
        raise ModelInputError("X must contain at least one row")
    if X.columns.has_duplicates:
        raise ModelInputError("X must not contain duplicate column names")
    names = tuple(str(name) for name in feature_names)
    if not names:
        raise ModelInputError("At least one feature is required")
    if len(names) != len(set(names)):
        raise ModelInputError("feature_names must not contain duplicates")
    missing = [name for name in names if name not in X.columns]
    if missing:
        raise ModelInputError("X is missing required features: %s" % ", ".join(missing))
    selected = X.loc[:, list(names)]
    non_numeric = [
        name
        for name in names
        if not is_numeric_dtype(selected[name].dtype)
        or is_bool_dtype(selected[name].dtype)
    ]
    if non_numeric:
        raise ModelInputError(
            "Features must be numeric (not bool): %s" % ", ".join(non_numeric)
        )
    if any(np.iscomplexobj(selected[name].to_numpy()) for name in names):
        raise ModelInputError("Complex-valued features are not supported")
    values = selected.to_numpy(dtype=float, copy=True)
    if np.isinf(values).any():
        raise ModelInputError("X must not contain positive or negative infinity")
    if not allow_nan and np.isnan(values).any():
        raise ModelInputError("X must not contain missing feature values")
    return selected, values


def validate_target(y: object, X: pd.DataFrame) -> np.ndarray:
    """Validate a finite, one-dimensional training target aligned with X."""

    if y is None:
        raise ModelInputError("y is required for supervised model fitting")
    if isinstance(y, pd.DataFrame):
        if y.shape[1] != 1:
            raise ModelInputError("y must be one-dimensional")
        y = y.iloc[:, 0]
    if isinstance(y, pd.Series):
        if not y.index.equals(X.index):
            raise ModelInputError("X and y indexes must be identical and in the same order")
        if not is_numeric_dtype(y.dtype) or is_bool_dtype(y.dtype):
            raise ModelInputError("y must be numeric (not bool)")
        raw_values = y.to_numpy(copy=True)
        if np.iscomplexobj(raw_values):
            raise ModelInputError("Complex-valued targets are not supported")
        values = raw_values.astype(float, copy=False)
    else:
        values = np.asarray(y)
        if values.ndim != 1:
            raise ModelInputError("y must be one-dimensional")
        if values.dtype.kind not in "iuf":
            raise ModelInputError("y must be numeric")
        if np.iscomplexobj(values):
            raise ModelInputError("Complex-valued targets are not supported")
        values = values.astype(float, copy=False)
    if len(values) != len(X):
        raise ModelInputError("X and y must contain the same number of rows")
    if not np.isfinite(values).all():
        raise ModelInputError(
            "y must contain only finite labels; filter unlabeled tail rows before fit"
        )
    return values
