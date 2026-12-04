from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from factorlab.models.receipts import PredictionProvenance, PredictionReceipt, REUSE, upgrade_exchange


def provenance(**kwargs):
    values = dict(model_id="ridge", implementation_id="ridge-v1", artifact_id="checkpoint",
        training_data_id="train", feature_id="features", prediction_data_id="inference",
        training_cutoff="2023-01-01", training_completed_at="2023-01-02T00:00:00Z",
        artifact_available_at="2023-01-02T00:00:00Z", max_label_exit="2022-12-30",
        role="test", score_semantics="higher_fitting_label", qualification="SYNTHETIC",
        experiment_id="experiment", window_id="window")
    return PredictionProvenance(**(values | kwargs))


def receipt(scores=(1.0, 2.0, 3.0), symbols=("A", "B", "C"), **kwargs):
    return PredictionReceipt(provenance(**kwargs), pd.DataFrame({
        "date": ["2023-01-03"] * len(scores), "symbol": symbols, "score": scores,
        "status": ["AVAILABLE" if np.isfinite(s) else "MISSING" for s in scores],
        "generated_at": "2023-01-02T01:00:00Z", "available_at": "2023-01-02T01:00:01Z"}))


def test_roundtrip_and_immutable_identity(tmp_path):
    original = receipt(scores=(1, np.nan, 3))
    path = tmp_path / "receipt.json"
    original.save(path)
    loaded = PredictionReceipt.load(path, expected_id=original.receipt_id)
    assert loaded.receipt_id == original.receipt_id
    frame = loaded.predictions
    frame.loc[0, "score"] = 100
    assert loaded.predictions.loc[0, "score"] == 1
    with pytest.raises(FileExistsError):
        original.save(path)
    with pytest.raises(ValueError, match="identity"):
        PredictionReceipt.load(path, expected_id="other")


def test_roles_statuses_and_temporal_boundaries():
    with pytest.raises(ValueError, match="role"):
        provenance(role="valid")
    with pytest.raises(ValueError, match="labels"):
        provenance(max_label_exit="2023-01-02")
    frame = receipt().predictions
    frame.loc[0, "status"] = "FAILED"
    with pytest.raises(ValueError, match="finite"):
        PredictionReceipt(provenance(), frame)
    frame = receipt().predictions
    frame["generated_at"] = "2022-12-31T00:00:00Z"
    with pytest.raises(ValueError, match="generation"):
        PredictionReceipt(provenance(), frame)
    with pytest.raises(ValueError, match="timezone"):
        provenance(training_completed_at="2023-01-02")


def test_upgrade_preserves_legacy_clocks_and_ids():
    frame = pd.DataFrame({"date": ["2023-01-03"], "symbol": ["A"], "score": [1.0],
        "status": ["AVAILABLE"], "model_id": ["old-model"], "artifact_id": ["old-checkpoint"],
        "data_id": ["old-bundle"], "feature_id": ["old-feature"], "training_cutoff": ["2023-01-01"],
        "training_completed_at": ["2026-12-04T01:00:00Z"],
        "prediction_available_at": ["2026-12-04T01:01:00Z"],
        "prediction_at": ["2023-01-03"], "role": ["valid"],
        "score_semantics": ["higher_fitting_label"], "qualification": [REUSE]})
    upgraded = upgrade_exchange(frame, implementation_id="old-source", training_data_id="old-train",
        experiment_id="old-experiment", window_id="old-window", source_ids=("old-receipt",),
        replay_available_at="2023-01-03T20:00:00Z")
    assert upgraded.provenance.role == "validation"
    assert upgraded.provenance.model_id == "old-model"
    assert upgraded.provenance.artifact_id == "old-checkpoint"
    assert upgraded.provenance.prediction_data_id == "old-bundle"
    assert upgraded.provenance.artifact_available_at is None
    assert pd.isna(upgraded.predictions.generated_at.iloc[0])
    assert upgraded.predictions.available_at.iloc[0].year == 2026
    assert upgraded.predictions.replay_available_at.iloc[0].year == 2023
    assert frame.prediction_at.iloc[0] == "2023-01-03"


def test_unknown_times_not_inferred_from_artifact_publication():
    p = replace(provenance(), training_completed_at=None, artifact_available_at=None)
    rows = receipt().predictions
    rows["generated_at"] = None
    rows["available_at"] = None
    result = PredictionReceipt(p, rows)
    assert result.provenance.training_completed_at is None
    assert result.predictions.generated_at.isna().all()
