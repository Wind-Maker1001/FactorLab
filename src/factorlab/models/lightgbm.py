"""Leakage-safe optional LightGBM regressor for cross-sectional ranking."""

from __future__ import annotations

from functools import partial
from types import SimpleNamespace
from importlib import import_module
from numbers import Integral, Real
from pathlib import Path
from time import perf_counter
from typing import Optional, Sequence, Type

from factorlab.compute import ComputeConfig
from .tree_compute import (fit_native, predict_native, prediction_compute,
                           resolve_tree_compute, stage_receipt, tree_parameters)

import numpy as np
import pandas as pd
from sklearn.impute import SimpleImputer

from .base import (
    ModelInputError,
    ModelNotFittedError,
    ResearchModel,
    validate_feature_frame,
    validate_target,
)


class LightGBMDependencyError(ImportError):
    """Raised when the optional LightGBM runtime cannot be imported."""


def _lightgbm_regressor_class() -> Type[object]:
    """Import LightGBM lazily so the FactorLab core remains dependency-light."""

    try:
        module = import_module("lightgbm")
        return module.LGBMRegressor
    except (ImportError, AttributeError) as exc:
        raise LightGBMDependencyError(
            "LightGBMResearchModel requires the optional dependency 'lightgbm'. "
            "Install a Python-compatible LightGBM build in the FactorLab "
            "research environment before fitting this model."
        ) from exc


def _positive_integer(name: str, value: object, *, minimum: int = 1) -> int:
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, Integral):
        raise ModelInputError("%s must be an integer >= %d" % (name, minimum))
    result = int(value)
    if result < minimum:
        raise ModelInputError("%s must be an integer >= %d" % (name, minimum))
    return result


def _finite_number(
    name: str,
    value: object,
    *,
    minimum: float,
    inclusive: bool = True,
) -> float:
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, Real):
        comparator = ">=" if inclusive else ">"
        raise ModelInputError("%s must be a finite number %s %s" % (name, comparator, minimum))
    result = float(value)
    valid = result >= minimum if inclusive else result > minimum
    if not np.isfinite(result) or not valid:
        comparator = ">=" if inclusive else ">"
        raise ModelInputError("%s must be a finite number %s %s" % (name, comparator, minimum))
    return result


def _fraction(name: str, value: object) -> float:
    result = _finite_number(name, value, minimum=0.0, inclusive=False)
    if result > 1.0:
        raise ModelInputError("%s must be in the interval (0, 1]" % name)
    return result


def _feature_names(value: Optional[Sequence[str]]) -> Optional[tuple]:
    if value is None:
        return None
    names = tuple(str(name) for name in value)
    if not names or any(not name for name in names):
        raise ModelInputError("feature_names must contain non-empty names")
    if len(names) != len(set(names)):
        raise ModelInputError("feature_names must not contain duplicates")
    return names


def _sample_weight(value: object, X: pd.DataFrame) -> np.ndarray | None:
    if value is None:
        return None
    weights = validate_target(value, X)
    if (weights < 0).any() or not (weights > 0).any():
        raise ModelInputError("sample weights must be nonnegative with positive total weight")
    return weights


class LightGBMResearchModel(ResearchModel):
    """LightGBM with train-only median imputation or finite external inputs.

    ``preprocessing="external"`` skips imputation. ``deterministic`` and
    ``force_col_wise`` override the compute backend defaults when specified.
    Fit accepts ``validation=(X, y)`` and optional ``early_stopping_rounds``;
    metric histories include both train and validation when supplied.

    LightGBM is deliberately optional. Importing this module does not import
    the native LightGBM package; a clear :class:`LightGBMDependencyError` is
    raised only when a caller attempts to fit the model without it installed.
    """

    def __init__(
        self,
        *,
        feature_names: Optional[Sequence[str]] = None,
        n_estimators: int = 200,
        learning_rate: float = 0.03,
        num_leaves: int = 15,
        max_depth: int = 5,
        feature_fraction: float = 0.8,
        bagging_fraction: float = 0.8,
        bagging_freq: int = 1,
        reg_alpha: float = 0.0,
        reg_lambda: float = 1.0,
        min_child_samples: int = 20,
        random_seed: int = 42,
        n_jobs: int = 1,
        compute: ComputeConfig | None = None,
        preprocessing: str = "median",
        deterministic: bool | None = None,
        force_col_wise: bool | None = None,
    ) -> None:
        if preprocessing not in ("median", "external"):
            raise ModelInputError("preprocessing must be median or external")
        for name, value in (("deterministic", deterministic), ("force_col_wise", force_col_wise)):
            if value is not None and not isinstance(value, bool):
                raise ModelInputError("%s must be boolean or None" % name)
        self.preprocessing = preprocessing
        self.deterministic = deterministic
        self.force_col_wise = force_col_wise
        self.requested_feature_names = _feature_names(feature_names)
        self.n_estimators = _positive_integer("n_estimators", n_estimators)
        self.learning_rate = _finite_number(
            "learning_rate", learning_rate, minimum=0.0, inclusive=False
        )
        self.num_leaves = _positive_integer("num_leaves", num_leaves, minimum=2)
        if isinstance(max_depth, (bool, np.bool_)) or not isinstance(max_depth, Integral):
            raise ModelInputError("max_depth must be -1 or a positive integer")
        self.max_depth = int(max_depth)
        if self.max_depth == 0 or self.max_depth < -1:
            raise ModelInputError("max_depth must be -1 or a positive integer")
        self.feature_fraction = _fraction("feature_fraction", feature_fraction)
        self.bagging_fraction = _fraction("bagging_fraction", bagging_fraction)
        self.bagging_freq = _positive_integer(
            "bagging_freq", bagging_freq, minimum=0
        )
        self.reg_alpha = _finite_number("reg_alpha", reg_alpha, minimum=0.0)
        self.reg_lambda = _finite_number("reg_lambda", reg_lambda, minimum=0.0)
        self.min_child_samples = _positive_integer(
            "min_child_samples", min_child_samples
        )
        self.random_seed = _positive_integer(
            "random_seed", random_seed, minimum=0
        )
        self.n_jobs = _positive_integer("n_jobs", n_jobs)
        if compute is not None:
            if not isinstance(compute, ComputeConfig):
                raise TypeError("compute must be a ComputeConfig or None")
            self.compute = compute

    @property
    def is_fitted(self) -> bool:
        return all(
            hasattr(self, attribute)
            for attribute in ("feature_names_", "imputer_", "estimator_")
        )

    def fit(
        self, X: pd.DataFrame, y: Optional[pd.Series] = None, *,
        sample_weight: pd.Series | np.ndarray | None = None,
        validation_sample_weight: pd.Series | np.ndarray | None = None,
        validation: tuple[pd.DataFrame, pd.Series] | None = None,
        early_stopping_rounds: int | None = None,
    ) -> "LightGBMResearchModel":
        if early_stopping_rounds is not None:
            early_stopping_rounds = _positive_integer("early_stopping_rounds", early_stopping_rounds)
            if validation is None:
                raise ModelInputError("early_stopping_rounds requires validation")
        if validation is not None and (not isinstance(validation, tuple) or len(validation) != 2):
            raise ModelInputError("validation must be an (X, y) tuple")
        if validation_sample_weight is not None and validation is None:
            raise ModelInputError("validation_sample_weight requires validation")
        started = perf_counter()
        if not isinstance(X, pd.DataFrame):
            raise ModelInputError("X must be a pandas DataFrame")
        names = self.requested_feature_names or tuple(str(column) for column in X.columns)
        selected, values = validate_feature_frame(X, names, allow_nan=self.preprocessing != "external")
        target = validate_target(y, X)
        weights = _sample_weight(sample_weight, X)
        all_missing = [
            name for offset, name in enumerate(names) if np.isnan(values[:, offset]).all()
        ]
        if all_missing:
            raise ModelInputError(
                "Training features cannot be entirely missing: %s"
                % ", ".join(all_missing)
            )

        config = getattr(self, "compute", None)
        regressor_class = _lightgbm_regressor_class() if config is None else None
        imputer = SimpleImputer(strategy="median") if self.preprocessing != "external" else None
        imputed = imputer.fit_transform(values) if imputer is not None else values
        training_frame = pd.DataFrame(
            imputed, index=selected.index, columns=list(names), dtype=float
        )
        validation_set = None
        if validation is not None:
            valid_X, valid_y = validation
            valid_selected, valid_values = validate_feature_frame(
                valid_X, names, allow_nan=self.preprocessing != "external"
            )
            valid_target = validate_target(valid_y, valid_X)
            valid_weights = _sample_weight(validation_sample_weight, valid_X)
            valid_values = imputer.transform(valid_values) if imputer is not None else valid_values
            validation_set = (pd.DataFrame(valid_values, index=valid_selected.index, columns=list(names)), valid_target)
        preprocessing_seconds = perf_counter() - started
        started = perf_counter()
        resolved = resolve_tree_compute("lightgbm", config) if config is not None else None
        resolution_seconds = perf_counter() - started
        if config is not None:
            regressor_class = _lightgbm_regressor_class()
        parameters = tree_parameters("lightgbm", resolved)
        for name in ("deterministic", "force_col_wise"):
            value = getattr(self, name)
            if value is not None:
                parameters[name] = value
        estimator = regressor_class(
            objective="regression",
            n_estimators=self.n_estimators,
            learning_rate=self.learning_rate,
            num_leaves=self.num_leaves,
            max_depth=self.max_depth,
            feature_fraction=self.feature_fraction,
            bagging_fraction=self.bagging_fraction,
            bagging_freq=self.bagging_freq,
            reg_alpha=self.reg_alpha,
            reg_lambda=self.reg_lambda,
            min_child_samples=self.min_child_samples,
            importance_type="gain",
            random_state=self.random_seed,
            bagging_seed=self.random_seed,
            feature_fraction_seed=self.random_seed,
            data_random_seed=self.random_seed,
            n_jobs=self.n_jobs,
            verbosity=1 if resolved is not None and resolved.device == "gpu" else -1,
            **parameters,
        )
        started = perf_counter()
        fit_options = {}
        if weights is not None:
            fit_options["sample_weight"] = weights
        if validation_set is not None:
            fit_options.update(eval_set=[(training_frame, target), validation_set],
                               eval_names=["train", "valid"], eval_metric="l2")
            if weights is not None or valid_weights is not None:
                fit_options["eval_sample_weight"] = [weights, valid_weights]
            if early_stopping_rounds is not None:
                runtime = import_module("lightgbm")
                fit_options["callbacks"] = [runtime.early_stopping(early_stopping_rounds, verbose=False)]
        # Preserve native compute logging and memory translation around the fit call.
        native_estimator = (SimpleNamespace(fit=partial(estimator.fit, **fit_options))
                            if fit_options else estimator)
        proof = fit_native("lightgbm", native_estimator, training_frame, target, resolved)
        native_seconds = perf_counter() - started
        receipt = (stage_receipt(resolved, "fit", preprocessing_seconds, native_seconds, proof)
                   if resolved is not None else None)

        # Publish fitted state only after every training operation succeeds.
        self.feature_names_ = tuple(selected.columns)
        self.imputer_ = imputer
        self.estimator_ = estimator
        if receipt is not None:
            receipt["resolution_seconds"] = resolution_seconds
            self.compute_ = receipt
            self.compute_records_ = [receipt]
        return self

    def __setstate__(self, state):
        """Migrate trusted pre-training-v1 pickle state using its original defaults."""
        self.__dict__.update({"preprocessing": "median", "deterministic": None,
                              "force_col_wise": None})
        self.__dict__.update(state)

    def predict(self, X: pd.DataFrame, *, compute: ComputeConfig | None = None) -> pd.Series:
        self._require_fitted()
        started = perf_counter()
        selected, values = validate_feature_frame(
            X, self.feature_names_, allow_nan=self.preprocessing != "external"
        )
        imputed = self.imputer_.transform(values) if self.imputer_ is not None else values
        prediction_frame = pd.DataFrame(
            imputed,
            index=selected.index,
            columns=list(self.feature_names_),
            dtype=float,
        )
        preprocessing_seconds = perf_counter() - started
        resolved = prediction_compute("lightgbm", self, compute)
        started = perf_counter()
        prediction, proof = predict_native("lightgbm", self.estimator_, prediction_frame, resolved)
        native_seconds = perf_counter() - started
        prediction = np.asarray(prediction, dtype=float)
        if prediction.ndim != 1 or len(prediction) != len(X):
            raise RuntimeError("LightGBM returned an invalid prediction shape")
        if not np.isfinite(prediction).all():
            raise RuntimeError("LightGBM returned non-finite predictions")
        if resolved is not None:
            receipt = stage_receipt(resolved, "predict", preprocessing_seconds, native_seconds, proof)
            self.__dict__.setdefault("compute_records_", []).append(receipt)
        return pd.Series(prediction, index=X.index, name="score", dtype=float)

    @property
    def evals_result_(self) -> dict:
        """Training and validation metric histories from the native estimator."""
        self._require_fitted()
        return self.estimator_.evals_result_

    @property
    def best_iteration_(self) -> int:
        """Native best iteration, or zero when early stopping was not used."""
        self._require_fitted()
        return self.estimator_.best_iteration_

    @property
    def feature_names(self) -> tuple:
        """Fitted feature names in the exact estimator input order."""

        self._require_fitted()
        return self.feature_names_

    @property
    def feature_importance(self) -> pd.Series:
        """Named gain importance reported by the fitted LightGBM estimator."""

        self._require_fitted()
        values = np.asarray(self.estimator_.feature_importances_, dtype=float)
        if values.ndim != 1 or len(values) != len(self.feature_names_):
            raise RuntimeError("LightGBM returned invalid feature importance")
        if not np.isfinite(values).all():
            raise RuntimeError("LightGBM returned non-finite feature importance")
        return pd.Series(
            values,
            index=pd.Index(self.feature_names_, name="feature"),
            name="importance",
            dtype=float,
        )

    def export_feature_importance(self, path: Path) -> None:
        """Export named feature importance as a stable two-column CSV."""

        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        self.feature_importance.rename_axis("feature").reset_index().to_csv(
            destination, index=False
        )

    def _require_fitted(self) -> None:
        if not self.is_fitted:
            raise ModelNotFittedError("LightGBMResearchModel must be fitted first")


__all__ = ["LightGBMDependencyError", "LightGBMResearchModel"]
