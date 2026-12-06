"""Time-separated probability fitting and independent calibration."""
from dataclasses import asdict

import numpy as np
import pandas as pd
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression

from factorlab.models.base import ModelInputError, TrainingRequest
from factorlab.models.classification import BinaryProbabilityModel
from factorlab.models.factory import DEFAULT_CATALOG
from .cohort import instant


def fit_pd(train, calibration, test, *, features, model="logistic", options=None,
           calibration_method="none"):
    """Fit on train, calibrate only on calibration, score untouched test.

    Maturity must precede the next partition's first decision. Test-label maturity
    is governed by the caller's evaluation_as_of cohort boundary.
    """
    frames = [pd.DataFrame(rows).copy() for rows in (train, calibration, test)]
    train, calibration, test = frames
    features = tuple(features)
    forbidden = {"label", "label_mature_at", "issuer_id", "event_group_id", "observation_at",
                 "features_available_at", "feature_source"}
    if forbidden.intersection(features):
        raise ModelInputError("Outcome and identity metadata cannot be model features")
    if calibration_method not in {"none", "sigmoid", "isotonic"}:
        raise ModelInputError("Unknown calibration method")
    options = dict(options or {})
    if (options.get("class_weight") is not None or options.get("scale_pos_weight", 1) != 1
            or options.get("is_unbalance", False)) and calibration_method == "none":
        raise ModelInputError("Imbalance weighting requires independent calibration")
    for frame in frames:
        if frame.empty:
            raise ModelInputError("Three nonempty independent time partitions required")
        for field in ("observation_at", "label_mature_at", "features_available_at"):
            frame[field] = frame[field].map(instant)
            if frame[field].isna().any():
                raise ModelInputError("Missing temporal evidence: " + field)
        if not frame.label.isin([0, 1]).all():
            raise ModelInputError("Binary labels 0/1 required")
        if (frame.features_available_at >= frame.observation_at).any():
            raise ModelInputError("Features were not available at observation")
        if (frame.label_mature_at < frame.observation_at).any():
            raise ModelInputError("Label maturity precedes observation")
    for earlier, later in zip(frames, frames[1:]):
        if earlier.label_mature_at.max() >= later.observation_at.min():
            raise ModelInputError("Partitions overlap or earlier labels are not mature")
    fitted = BinaryProbabilityModel(features, model=model, options=options)
    result = fitted.train(TrainingRequest(train.loc[:, features], train.label,
        loss="binary_log_loss", validation_metric="binary_log_loss",
        decision_cutoff=calibration.observation_at.min(), label_exit_dates=train.label_mature_at,
        feature_identity=features, model_identity=model))
    raw = fitted.predict(test.loc[:, features]).to_numpy()
    prediction = raw.copy()
    evidence = {"method": calibration_method, "rows": len(calibration),
                "max_label_mature_at": calibration.label_mature_at.max().isoformat()}
    if calibration_method != "none":
        if calibration.label.nunique() != 2:
            raise ModelInputError("Independent calibration requires both classes")
        calibration_raw = fitted.predict(calibration.loc[:, features]).to_numpy()
        if calibration_method == "isotonic":
            calibrator = IsotonicRegression(out_of_bounds="clip").fit(calibration_raw, calibration.label)
            prediction = calibrator.predict(raw)
            evidence.update(x_thresholds=calibrator.X_thresholds_.tolist(),
                            y_thresholds=calibrator.y_thresholds_.tolist())
        else:
            def logit(values):
                values = np.clip(values, np.finfo(float).eps, 1 - np.finfo(float).eps)
                return np.log(values / (1 - values)).reshape(-1, 1)
            calibrator = LogisticRegression(penalty=None).fit(logit(calibration_raw), calibration.label)
            prediction = calibrator.predict_proba(logit(raw))[:, 1]
            evidence.update(coefficient=calibrator.coef_.tolist(), intercept=calibrator.intercept_.tolist())
    identity = model if model == "logistic" else model + "_classifier"
    registration = DEFAULT_CATALOG.resolve(identity, "binary-v1")
    predictions = test.copy()
    predictions["pd_raw"] = raw
    predictions["pd"] = prediction
    return {"predictions": predictions, "training_result": asdict(result),
            "training_context": fitted.training_context_, "calibration": evidence,
            "registration": {"model_id": registration.model_id,
                             "implementation_version": registration.implementation_version,
                             "capabilities": asdict(registration.capabilities),
                             "effective_parameters": dict(registration.effective_parameters(fitted))},
            "model": {"name": model, "options": options,
                      "parameters": fitted.estimator.get_params(),
                      "preprocessing": fitted.fitted_preprocessing_state}}
