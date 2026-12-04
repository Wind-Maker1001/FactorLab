"""Freeze governed training receipts without fitting a second time."""
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from factorlab.forward.model_bundle import (
    ModelBundleError, freeze_trained_model, load_model_bundle, save_model_bundle,
)
from factorlab.models.base import TrainingRequest


HASHES = dict(source_dataset_sha256="a" * 64, source_sha256="b" * 64,
              universe_version="c" * 64, research_contract_sha256="d" * 64,
              git_commit="e" * 40)


def _freeze(model, name, params, **overrides):
    options = dict(model_name=name, params=params, feature_names=["x"], target="y",
                   training_asof="2020-01-10", training_window=["2020-01-01", "2020-01-06"],
                   max_label_exit_date="2020-01-07", training_rows=6, seed=42)
    options.update(overrides)
    return freeze_trained_model(model, **options)


@pytest.mark.parametrize("name", ["ridge", "lightgbm", "xgboost", "mlp", "gru"])
def test_freeze_existing_train_roundtrip_without_refit(tmp_path, name, monkeypatch):
    from factorlab.forward.model_bundle import _construct_model
    params = {"alpha": 1.0} if name == "ridge" else (
        {"max_epochs": 1, "batch_size": 3, "dropout": 0.0} if name in {"mlp", "gru"}
        else {"n_estimators": 2})
    if name in {"mlp", "gru"}:
        pytest.importorskip("torch")
    if name in {"lightgbm", "xgboost"}:
        pytest.importorskip(name)
    options = {}
    X = pd.DataFrame({"x": np.arange(6, dtype=float)})
    if name == "gru":
        from factorlab.models.factory import FeatureRequirement
        from factorlab.dataset.sampling import HistorySampler
        params["sequence_length"] = 2
        requirement = FeatureRequirement(("x",), "train_mean_mask", "reject", True,
                                         representation="sequence", sequence_length=2)
        frame = X.assign(date=pd.date_range("2020-01-01", periods=6), symbol="A")
        keys = pd.MultiIndex.from_frame(frame[["date", "symbol"]])
        X = HistorySampler(frame, calendar=frame.date, requirement=requirement).sample(keys, role="train")
        options["requirement"] = requirement
    model, _ = _construct_model(name, params, ("x",), 42)
    index = X.index if isinstance(X, pd.DataFrame) else X.keys
    y = pd.Series(np.arange(6, dtype=float) / 10, index=index)
    receipt = model.train(TrainingRequest(X=X, y=y, input_layout="sequence" if name == "gru" else "tabular",
        decision_cutoff="2020-01-10", mature_label_boundary="2020-01-10",
        label_exit_dates=pd.Series(pd.to_datetime(["2020-01-07"] * 6), index=index),
        feature_identity=("x",)))
    expected = model.predict(X)
    def no_fit(*args, **kwargs):
        raise AssertionError("freeze must not retrain")
    with monkeypatch.context() as patch:
        patch.setattr(type(model), "fit", no_fit)
        fitted = _freeze(model, name, params, **options)
        saved = save_model_bundle(fitted, tmp_path, version="v1", **HASHES)
    assert model.training_result_ is receipt
    assert fitted.training_provenance["training_result"]["available_at"] == receipt.available_at
    loaded = load_model_bundle(saved.path)
    pd.testing.assert_series_equal(loaded.predict(X), expected)
    assert loaded.metadata["training_provenance"]["declared_context"]["training_window"] == ["2020-01-01", "2020-01-06"]


def test_freeze_rejects_failed_and_conflicting_original_context(tmp_path):
    from factorlab.models.ridge import RidgeResearchModel
    model = RidgeResearchModel(feature_names=["x"], alpha=1.0)
    model.train(TrainingRequest(pd.DataFrame({"x": [1., 2., 3.]}), pd.Series([1., 2., 3.])))
    result = model.training_result_
    model.training_result_ = replace(result, status="failed")
    with pytest.raises(ModelBundleError, match="successful TrainingResult"):
        _freeze(model, "ridge", {"alpha": 1.0})
    model.training_result_ = result
    model.training_context_["max_label_exit"] = "2020-01-08"
    with pytest.raises(ModelBundleError, match="original training context"):
        _freeze(model, "ridge", {"alpha": 1.0})
    model.training_context_.pop("max_label_exit")
    fitted = _freeze(model, "ridge", {"alpha": 1.0})
    assert "max_label_exit" in fitted.training_provenance["recovered_context_fields"]
    assert "max_label_exit" not in model.training_context_
    model.alpha = 2.0
    with pytest.raises(ModelBundleError, match="changed after fitting"):
        save_model_bundle(fitted, tmp_path, version="v1", **HASHES)


@pytest.mark.parametrize("overrides, message", [
    ({"training_asof": "2020-01-06"}, "label maturity"),
    ({"mature_label_boundary": "2020-01-06"}, "label maturity"),
    ({"seed": 43}, "seed"),
    ({"feature_names": ["other"]}, "feature_names"),
    ({"training_rows": 0}, "training_rows"),
    ({"training_window": ["2020-01-07", "2020-01-06"]}, "ordered"),
])
def test_freeze_rejects_inconsistent_declarations(overrides, message):
    from factorlab.models.ridge import RidgeResearchModel
    model = RidgeResearchModel(feature_names=["x"], alpha=1.0)
    model.train(TrainingRequest(pd.DataFrame({"x": [1., 2., 3.]}), pd.Series([1., 2., 3.])))
    with pytest.raises(ModelBundleError, match=message):
        _freeze(model, "ridge", {"alpha": 1.0}, **overrides)


def test_freeze_requires_receipt_and_selection_maturity():
    from factorlab.models.ridge import RidgeResearchModel
    model = RidgeResearchModel(feature_names=["x"], alpha=1.0)
    X, y = pd.DataFrame({"x": [1., 2., 3.]}), pd.Series([1., 2., 3.])
    model.fit(X, y)
    with pytest.raises(ModelBundleError, match="successful TrainingResult"):
        _freeze(model, "ridge", {"alpha": 1.0})
    model.train(TrainingRequest(X, y))
    model.training_context_["selection_used"] = True
    with pytest.raises(ModelBundleError, match="checkpoint selection"):
        _freeze(model, "ridge", {"alpha": 1.0})
    fitted = _freeze(model, "ridge", {"alpha": 1.0},
                     validation_window=["2020-01-07", "2020-01-08"],
                     validation_max_label_exit_date="2020-01-09")
    assert fitted.max_label_exit_date == "2020-01-09"


def test_factor_score_freeze_does_not_require_training_attempt():
    from factorlab.models.factor_score import FactorScoreModel
    model = FactorScoreModel({"x": 1.0}).fit(pd.DataFrame({"x": [1.0]}))
    fitted = _freeze(model, "factor_score", {"weights": {"x": 1.0}})
    assert fitted.training_provenance["training_result"] is None
    assert not hasattr(model, "training_result_")
