"""Train-only preprocessing and binary probability research models."""
from __future__ import annotations

from importlib import import_module

import numpy as np
import pandas as pd
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

from .base import (ModelInputError, ModelNotFittedError, ResearchModel,
                   validate_feature_frame, validate_target)


class BinaryProbabilityModel(ResearchModel):
    """Probability contract; no validation labels enter estimator fitting."""

    supported_losses = ("binary_log_loss",)

    def __init__(self, features, *, model="logistic", options=None):
        self.feature_names = tuple(features)
        self.model_name = model
        self.options = dict(options or {})
        if model not in {"logistic", "lightgbm", "xgboost"}:
            raise ModelInputError("Unknown binary model: " + model)
        if model == "logistic" and self.options.get("penalty", "none") not in {"none", "l2"}:
            raise ModelInputError("Logistic penalty must be none or l2")
        objective = "binary" if model == "lightgbm" else "binary:logistic"
        if "objective" in self.options and self.options["objective"] != objective:
            raise ModelInputError("Binary classifiers require the binary probability objective")
        self.estimator = None

    def matches_registration(self, model_id):
        return self.model_name == model_id.removesuffix('_classifier')

    @property
    def random_seed(self):
        return self.options.get('random_state', 0)

    @property
    def is_fitted(self):
        return self.estimator is not None

    def fit(self, X, y=None, *, sample_weight=None):
        _, values = validate_feature_frame(X, self.feature_names, allow_nan=True)
        target = validate_target(y, X)
        if set(np.unique(target)) != {0, 1}:
            raise ModelInputError("Binary training requires both labels 0 and 1")
        if np.isnan(values).all(axis=0).any():
            raise ModelInputError("All-missing training features are not supported")
        self.imputer = SimpleImputer(strategy="median")
        values = self.imputer.fit_transform(values)
        options = dict(self.options)
        if self.model_name == "logistic":
            penalty = options.pop("penalty", "none")
            if penalty not in {"none", "l2"}:
                raise ModelInputError("Logistic penalty must be none or l2")
            self.scaler = StandardScaler().fit(values)
            values = self.scaler.transform(values)
            self.estimator = LogisticRegression(penalty=None if penalty == "none" else penalty,
                **({"max_iter": 1000, "random_state": 0} | options))
        elif self.model_name in {"lightgbm", "xgboost"}:
            library, name = (("lightgbm", "LGBMClassifier") if self.model_name == "lightgbm"
                             else ("xgboost", "XGBClassifier"))
            objective = "binary" if library == "lightgbm" else "binary:logistic"
            self.estimator = getattr(import_module(library), name)(
                **({"objective": objective, "n_jobs": 1, "random_state": 0} | options))
        else:
            raise ModelInputError("Unknown binary model: " + self.model_name)
        self.estimator.fit(values, target, sample_weight=sample_weight)
        self.fitted_preprocessing_state = {
            "features": list(self.feature_names), "imputation_medians": self.imputer.statistics_.tolist(),
            "standardization_mean": self.scaler.mean_.tolist() if self.model_name == "logistic" else None,
            "standardization_scale": self.scaler.scale_.tolist() if self.model_name == "logistic" else None}
        return self

    def predict(self, X):
        if not self.is_fitted:
            raise ModelNotFittedError("Fit before predicting probabilities")
        _, values = validate_feature_frame(X, self.feature_names, allow_nan=True)
        values = self.imputer.transform(values)
        if self.model_name == "logistic":
            values = self.scaler.transform(values)
        return pd.Series(self.estimator.predict_proba(values)[:, 1], index=X.index, name="pd")
