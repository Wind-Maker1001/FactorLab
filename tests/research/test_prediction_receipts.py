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


@pytest.mark.parametrize("selection_used", [False, True])
def test_upgrade_preserves_session_maturity_and_unknown_clocks(tmp_path, selection_used):
    from factorlab.labels.forward_return import build_forward_excess_return_labels

    calendar = pd.to_datetime(["2023-06-28", "2023-06-29", "2023-06-30", "2023-07-03", "2023-07-05"])
    bars = pd.DataFrame({"date": calendar, "symbol": "A", "adj_open": [10., 11., 12., 13., 14.]})
    labels = build_forward_excess_return_labels(
        bars, bars[["date", "adj_open"]], holding_days=1, calendar=calendar)
    assert labels.exit_date.iloc[0] == pd.Timestamp("2023-06-30")
    assert labels.exit_date.iloc[2] == pd.Timestamp("2023-07-05")
    cutoff = "2023-06-28"
    assert labels.exit_date.iloc[0] > pd.Timestamp(cutoff)
    completed = "2026-12-04T10:00:00Z"
    available = "2026-12-04T10:00:01Z"
    frame = pd.DataFrame({"date": ["2023-06-30"], "symbol": ["A"], "score": [1.],
        "status": ["AVAILABLE"], "model_id": ["model"], "artifact_id": ["artifact"],
        "data_id": ["data"], "feature_id": ["features"], "training_cutoff": [cutoff],
        "training_completed_at": [completed], "prediction_available_at": [available],
        "prediction_at": ["2023-06-30"], "role": ["valid"],
        "score_semantics": ["higher_fitting_label"], "qualification": [REUSE]})
    selection_exit = labels.exit_date.iloc[2].strftime("%Y-%m-%d") if selection_used else None
    upgraded = upgrade_exchange(frame, implementation_id="implementation", training_data_id="train",
        experiment_id="experiment", window_id="window", source_ids=("source",),
        max_label_exit=None, selection_used=selection_used, selection_label_exit=selection_exit)
    path = tmp_path / "receipt.json"
    upgraded.save(path)
    loaded = PredictionReceipt.load(path, expected_id=upgraded.receipt_id)
    assert loaded.provenance.selection_used == selection_used
    assert loaded.provenance.selection_label_exit == selection_exit
    assert loaded.provenance.max_label_exit is None
    assert loaded.provenance.training_cutoff == cutoff
    assert loaded.provenance.training_completed_at == completed
    assert loaded.provenance.artifact_available_at is None
    assert loaded.provenance.role == "validation"
    assert loaded.predictions.generated_at.isna().all()
    assert loaded.predictions.available_at.eq(pd.Timestamp(available)).all()
    assert loaded.predictions.replay_available_at.isna().all()
    with pytest.raises(FileExistsError):
        upgraded.save(path)


def test_unknown_times_not_inferred_from_artifact_publication():
    p = replace(provenance(), training_completed_at=None, artifact_available_at=None)
    rows = receipt().predictions
    rows["generated_at"] = None
    rows["available_at"] = None
    result = PredictionReceipt(p, rows)
    assert result.provenance.training_completed_at is None
    assert result.predictions.generated_at.isna().all()
