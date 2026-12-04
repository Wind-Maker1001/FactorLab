"""Leakage-safe optional XGBoost regressor for cross-sectional ranking."""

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


class XGBoostDependencyError(ImportError):
    """Raised when the optional XGBoost runtime cannot be imported."""


def _xgboost_regressor_class() -> Type[object]:
    """Import XGBoost lazily so the FactorLab core remains dependency-light."""

    try:
        module = import_module("xgboost")
        return module.XGBRegressor
    except (ImportError, AttributeError) as exc:
        raise XGBoostDependencyError(
            "XGBoostResearchModel requires the optional dependency 'xgboost'. "
            "Install a Python-compatible XGBoost build in the FactorLab "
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


class XGBoostResearchModel(ResearchModel):
    """Small, deterministic XGBoost model with train-only median imputation."""

    def __init__(
        self,
        *,
        feature_names: Optional[Sequence[str]] = None,
        n_estimators: int = 200,
        learning_rate: float = 0.03,
        max_depth: int = 3,
        min_child_weight: float = 1.0,
        subsample: float = 0.8,
        colsample_bytree: float = 0.8,
        reg_alpha: float = 0.0,
        reg_lambda: float = 1.0,
        gamma: float = 0.0,
        random_seed: int = 42,
        n_jobs: int = 1,
        compute: ComputeConfig | None = None,
        preprocessing: str = "median",
    ) -> None:
        if preprocessing not in ("median", "external"):
            raise ModelInputError("preprocessing must be median or external")
        self.preprocessing = preprocessing
        self.requested_feature_names = _feature_names(feature_names)
        self.n_estimators = _positive_integer("n_estimators", n_estimators)
        self.learning_rate = _finite_number(
            "learning_rate", learning_rate, minimum=0.0, inclusive=False
        )
        self.max_depth = _positive_integer("max_depth", max_depth)
        self.min_child_weight = _finite_number(
            "min_child_weight", min_child_weight, minimum=0.0
        )
        self.subsample = _fraction("subsample", subsample)
        self.colsample_bytree = _fraction("colsample_bytree", colsample_bytree)
        self.reg_alpha = _finite_number("reg_alpha", reg_alpha, minimum=0.0)
        self.reg_lambda = _finite_number("reg_lambda", reg_lambda, minimum=0.0)
        self.gamma = _finite_number("gamma", gamma, minimum=0.0)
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
    ) -> "XGBoostResearchModel":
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
        regressor_class = _xgboost_regressor_class() if config is None else None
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
        resolved = resolve_tree_compute("xgboost", config) if config is not None else None
        resolution_seconds = perf_counter() - started
        if config is not None:
            regressor_class = _xgboost_regressor_class()
        parameters = tree_parameters("xgboost", resolved)
        if early_stopping_rounds is not None:
            parameters["early_stopping_rounds"] = early_stopping_rounds
        estimator = regressor_class(
            objective="reg:squarederror",
            n_estimators=self.n_estimators,
            learning_rate=self.learning_rate,
            max_depth=self.max_depth,
            min_child_weight=self.min_child_weight,
            subsample=self.subsample,
            colsample_bytree=self.colsample_bytree,
            reg_alpha=self.reg_alpha,
            reg_lambda=self.reg_lambda,
            gamma=self.gamma,
            importance_type="gain",
            random_state=self.random_seed,
            seed=self.random_seed,
            n_jobs=self.n_jobs,
            tree_method="hist",
            verbosity=0,
            **parameters,
        )
        started = perf_counter()
        fit_options = {}
        if weights is not None:
            fit_options["sample_weight"] = weights
        if validation_set is not None:
            fit_options["eval_set"] = [(training_frame, target), validation_set]
            if weights is not None or valid_weights is not None:
                fit_options["sample_weight_eval_set"] = [weights, valid_weights]
        native_estimator = (SimpleNamespace(fit=partial(estimator.fit, **fit_options),
                                            get_booster=estimator.get_booster)
                            if fit_options else estimator)
        proof = fit_native("xgboost", native_estimator, training_frame, target, resolved)
        native_seconds = perf_counter() - started
        receipt = (stage_receipt(resolved, "fit", preprocessing_seconds, native_seconds, proof)
                   if resolved is not None else None)

        # Publish fitted state only after every training operation succeeds.
        self.feature_names_ = tuple(selected.columns)
        self.imputer_ = imputer
        self.estimator_ = estimator
        self.evals_result_ = estimator.evals_result() if validation is not None else {}
        self.best_iteration_ = estimator.best_iteration if early_stopping_rounds is not None else None
        if receipt is not None:
            receipt["resolution_seconds"] = resolution_seconds
            self.compute_ = receipt
            self.compute_records_ = [receipt]
        return self

    def __setstate__(self, state):
        """Migrate trusted pre-training-v1 pickle state using its original defaults."""
        self.__dict__.update({"preprocessing": "median", "best_iteration_": None,
                              "evals_result_": {}})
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
        resolved = prediction_compute("xgboost", self, compute)
        started = perf_counter()
        native_resolved = resolved if compute is not None or getattr(self, "compute", None) is not None else None
        prediction, proof = predict_native("xgboost", self.estimator_, prediction_frame, native_resolved,
                                           iteration_range=(0, self.best_iteration_ + 1)
                                           if self.best_iteration_ is not None else None)
        native_seconds = perf_counter() - started
        prediction = np.asarray(prediction, dtype=float)
        if prediction.ndim != 1 or len(prediction) != len(X):
            raise RuntimeError("XGBoost returned an invalid prediction shape")
        if not np.isfinite(prediction).all():
            raise RuntimeError("XGBoost returned non-finite predictions")
        if resolved is not None:
            receipt = stage_receipt(resolved, "predict", preprocessing_seconds, native_seconds, proof)
            self.__dict__.setdefault("compute_records_", []).append(receipt)
        return pd.Series(prediction, index=X.index, name="score", dtype=float)

    @property
    def feature_names(self) -> tuple:
        """Fitted feature names in the exact estimator input order."""

        self._require_fitted()
        return self.feature_names_

    @property
    def feature_importance(self) -> pd.Series:
        """Named gain importance reported by the fitted XGBoost estimator."""

        self._require_fitted()
        values = np.asarray(self.estimator_.feature_importances_, dtype=float)
        if values.ndim != 1 or len(values) != len(self.feature_names_):
            raise RuntimeError("XGBoost returned invalid feature importance")
        if not np.isfinite(values).all():
            raise RuntimeError("XGBoost returned non-finite feature importance")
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
            raise ModelNotFittedError("XGBoostResearchModel must be fitted first")


__all__ = ["XGBoostDependencyError", "XGBoostResearchModel"]
