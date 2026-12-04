"""Neural final-fit authorization, maturity and independent artifact restoration."""
import json
import zipfile

import numpy as np
import pandas as pd
import pytest

from factorlab.forward.model_bundle import (
    BundleIntegrityError, FinalModelFit, ModelBundleError,
    fit_final_model, load_model_bundle, save_model_bundle,
)

pytest.importorskip("torch")
pytest.importorskip("factorlab.models.neural")


def _data():
    dates = pd.date_range("2020-01-01", periods=8)
    return pd.DataFrame({"date": dates, "symbol": "A", "exit_date": dates,
                         "x": np.arange(8, dtype=float), "y": np.arange(8, dtype=float) / 10})


def _save(fitted, root):
    return save_model_bundle(fitted, root, version="v1", source_dataset_sha256="a" * 64,
                             source_sha256="b" * 64, universe_version="c" * 64,
                             research_contract_sha256="d" * 64, git_commit="e" * 40)


@pytest.mark.parametrize("name", ["mlp", "gru"])
def test_neural_roundtrip_maturity_and_activation(tmp_path, name):
    data = _data()
    options = {}
    params = {"max_epochs": 2, "batch_size": 3, "dropout": 0.0}
    if name == "gru":
        from factorlab.models.factory import FeatureRequirement
        from factorlab.dataset.sampling import HistorySampler
        requirement = FeatureRequirement(("x",), "train_mean_mask", "reject", True,
                                         representation="sequence", sequence_length=2)
        params["sequence_length"] = 2
        options = dict(historical_source=data, calendar=data.date, requirement=requirement)
    fitted = fit_final_model(data, model_name=name, params=params, feature_names=["x"],
                             target="y", training_asof="2020-01-06", **options)
    assert fitted.training_rows == 6
    assert fitted.model._stats.means == (2.5,)
    assert fitted.neural_training["validation_window"] is None
    receipt = fitted.neural_training["training_result"]
    assert pd.Timestamp(receipt["available_at"]) >= pd.Timestamp(receipt["training_completed_at"])
    assert pd.Timestamp(receipt["training_completed_at"]).year > 2020
    bundle = _save(fitted, tmp_path)
    assert bundle.metadata["bundle_format_version"] == 3
    assert {p.name for p in bundle.path.iterdir()} == {"metadata.json", "model.zip"}
    with zipfile.ZipFile(bundle.path / "model.zip") as archive:
        assert set(archive.namelist()) == {"manifest.json", "state_dict.pt"}
        assert json.loads(archive.read("manifest.json"))["forward_metadata_sha256"] == bundle.metadata["metadata_sha256"]
    X = data[["x"]]
    if name == "gru":
        keys = pd.MultiIndex.from_frame(data[["date", "symbol"]])
        X = HistorySampler(data, calendar=data.date, requirement=requirement).sample(keys, role="inference")
    restored = load_model_bundle(bundle.path, expected_model_name=name, expected_feature_names=["x"])
    pd.testing.assert_series_equal(restored.predict(X), fitted.predict(X))
    # The result of an arbitrary research fit cannot activate a forward bundle.
    forged = FinalModelFit(fitted.model, name, fitted.parameters, ("x",), "y",
                           "2020-01-06", "2020-01-06", 42, 6)
    with pytest.raises(ModelBundleError, match="unmodified result"):
        _save(forged, tmp_path / "forged")
    fitted.model._stats = type(fitted.model._stats)((99.0,), (1.0,))
    with pytest.raises(ModelBundleError, match="changed after fitting"):
        _save(fitted, tmp_path / "modified")
    artifact = bundle.path / "model.zip"
    artifact.write_bytes(artifact.read_bytes() + b"changed")
    with pytest.raises(BundleIntegrityError, match="model_sha256"):
        load_model_bundle(bundle.path)
