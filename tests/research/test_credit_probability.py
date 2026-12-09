import numpy as np
import pandas as pd
import pytest
from sklearn.metrics import average_precision_score, brier_score_loss, log_loss, roc_auc_score
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

from factorlab.models.base import ModelInputError, TrainingRequest
from factorlab.models.classification import BinaryProbabilityModel
from factorlab.research.credit_risk.models import fit_pd
from factorlab.research.credit_risk.evaluation import evaluate


def partition(year, x=(-2., -1., 1., 2.)):
    return pd.DataFrame({"x": x, "label": [0, 1, 0, 1],
        "issuer_id": ["a", "b", "a", "c"], "event_group_id": [None, "e", None, "e"],
        "observation_at": pd.Timestamp(f"{year}-01-01", tz="UTC"),
        "features_available_at": pd.Timestamp(f"{year-1}-12-31", tz="UTC"),
        "label_mature_at": pd.Timestamp(f"{year}-06-01", tz="UTC")})


def test_fit_is_train_only_and_returns_log_loss_evidence():
    train, calibration, test = [partition(year) for year in [2020, 2021, 2022]]
    train.loc[0, "x"] = np.nan
    result = fit_pd(train, calibration, test, features=["x"], options={"penalty": "l2"})
    changed = test.copy()
    changed["label"] = 1 - changed.label
    again = fit_pd(train, calibration, changed, features=["x"], options={"penalty": "l2"})
    np.testing.assert_allclose(result["predictions"].pd, again["predictions"].pd)
    assert result["model"]["preprocessing"]["imputation_medians"] == [1.0]
    assert result["training_result"]["losses"]["train"]["binary_log_loss"][0] > 0
    assert result["training_context"]["loss"] == "binary_log_loss"


@pytest.mark.parametrize("field,value", [("label_mature_at", "2021-01-01"),
                                        ("features_available_at", "2020-01-01"),
                                        ("features_available_at", "2020-02-01")])
def test_temporal_leakage_rejected(field, value):
    train = partition(2020)
    train[field] = pd.Timestamp(value, tz="UTC")
    with pytest.raises(ModelInputError):
        fit_pd(train, partition(2021), partition(2022), features=["x"])


def test_weighted_probability_requires_calibration():
    with pytest.raises(ModelInputError, match="independent calibration"):
        fit_pd(partition(2020), partition(2021), partition(2022), features=["x"],
               options={"class_weight": "balanced"})
    result = fit_pd(partition(2020), partition(2021), partition(2022), features=["x"],
                    options={"class_weight": "balanced", "penalty": "l2"}, calibration_method="sigmoid")
    assert result["calibration"]["method"] == "sigmoid"
    assert result["predictions"].pd.between(0, 1).all()


def test_metrics_exact_and_single_class():
    frame = partition(2022)
    frame["pd"] = [.1, .8, .4, .6]
    report = evaluate(frame, bins=2, risk_groups=2)
    m = report["metrics"]
    assert m["roc_auc"] == roc_auc_score(frame.label, frame.pd)
    assert m["average_precision"] == average_precision_score(frame.label, frame.pd)
    assert m["brier"] == brier_score_loss(frame.label, frame.pd)
    assert m["log_loss"] == log_loss(frame.label, frame.pd)
    assert m["ks"] == 1
    assert report["calibration_bins"][0]["mean_pd"] == .25
    assert report["issuer"]["groups"] == 3
    assert report["event_group"]["groups"] == 1
    assert report["event_group"]["metrics"]["roc_auc"] is None
    frame.label = 0
    one = evaluate(frame)["metrics"]
    assert one["roc_auc"] is one["average_precision"] is one["ks"] is None
    assert np.isfinite(one["log_loss"])


def test_logistic_matches_mature_library_and_calibration_ignores_test_labels():
    train, calibration, test = [partition(year) for year in [2020, 2021, 2022]]
    scaler = StandardScaler().fit(train[["x"]])
    expected = LogisticRegression(penalty="l2", C=.3, max_iter=1000).fit(
        scaler.transform(train[["x"]]), train.label)
    result = fit_pd(train, calibration, test, features=["x"], options={"penalty": "l2", "C": .3})
    np.testing.assert_allclose(result["predictions"].pd,
                               expected.predict_proba(scaler.transform(test[["x"]]))[:, 1])
    calibrated = fit_pd(train, calibration, test, features=["x"], calibration_method="isotonic")
    test.label = 1 - test.label
    again = fit_pd(train, calibration, test, features=["x"], calibration_method="isotonic")
    np.testing.assert_array_equal(calibrated["predictions"].pd, again["predictions"].pd)
    assert calibrated["registration"]["capabilities"]["supported_losses"] == ("binary_log_loss",)


@pytest.mark.parametrize("solver", ["sag", "saga"])
@pytest.mark.parametrize("seed_options,expected", [({}, 0), ({"random_state": 17}, 17),
                                                   ({"random_state": None}, None)])
def test_logistic_random_solver_seed_override_and_reproducibility(solver, seed_options, expected):
    rng = np.random.default_rng(82)
    X = pd.DataFrame(rng.normal(size=(128, 3)), columns=list("abc"))
    y = pd.Series((X.a + rng.normal(size=len(X)) > 0).astype(int))
    options = {"solver": solver, "penalty": "l2", **seed_options}
    first = BinaryProbabilityModel(list("abc"), options=options).fit(X, y)
    assert first.estimator.random_state == first.random_seed == expected
    if expected is not None:
        second = BinaryProbabilityModel(list("abc"), options=options).fit(X, y)
        np.testing.assert_array_equal(first.predict(X), second.predict(X))
        np.testing.assert_array_equal(first.estimator.coef_, second.estimator.coef_)


def test_regression_loss_not_accepted_by_probability_model():
    rows = partition(2020)
    with pytest.raises(ModelInputError, match="does not support mse"):
        BinaryProbabilityModel(["x"]).train(TrainingRequest(rows[["x"]], rows.label))
