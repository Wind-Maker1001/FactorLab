from dataclasses import FrozenInstanceError

import numpy as np
import pandas as pd
import pytest

from factorlab.dataset.identity import IDENTITY_ATTR, seal
from factorlab.dataset.preprocessing import TrainFittedPreprocessor
from factorlab.errors import SchemaError


@pytest.fixture
def dataset():
    frame = pd.DataFrame({
        "date": pd.to_datetime(["2024-01-01", "2024-01-02", "2024-02-01"]),
        "symbol": ["A", "A", "A"],
        "exit_date": pd.to_datetime(["2024-01-03", "2024-01-04", "2024-02-05"]),
        "x": [1.0, 3.0, 1000.0], "constant": [7.0, 7.0, np.nan],
        "sparse": [np.nan, 5.0, np.inf],
    })
    frame.attrs[IDENTITY_ATTR] = seal({"dataset": "fixture"})
    return frame


def fit(dataset, **kwargs):
    options = dict(role="train", training_keys=dataset.loc[:1, ["date", "symbol"]],
                   features=["x", "constant", "sparse"],
                   decision_cutoff="2024-01-10", mature_label_boundary="2024-01-04")
    options.update(kwargs)
    return TrainFittedPreprocessor.fit(dataset, **options)


def test_heldout_perturbation_and_immutable_state(dataset):
    processor = fit(dataset)
    changed = dataset.copy()
    changed.loc[2, ["x", "constant", "sparse"]] = [-1e20, 8e30, -np.inf]
    assert fit(changed).to_state() == processor.to_state()
    before = processor.to_state()
    processor.transform(changed)
    assert processor.to_state() == before
    with pytest.raises(FrozenInstanceError):
        processor.means = (0.0,)
    detached = processor.to_state()
    detached["means"][0] = 999
    assert processor.means[0] == 2


def test_order_imputation_and_constant_columns(dataset):
    processor = fit(dataset)
    output = processor.transform(dataset[["sparse", "constant", "x"]])
    assert list(output) == ["x", "constant", "sparse"]
    np.testing.assert_array_equal(output.iloc[:2].to_numpy(), [[-1, 0, 0], [1, 0, 0]])
    np.testing.assert_array_equal(output.iloc[2].to_numpy(), [998, 0, 0])
    assert processor.means == (2, 7, 5)
    assert processor.scales == (1, 1, 1)


def test_new_inference_source_keeps_original_training_statistics(dataset):
    processor = fit(dataset)
    incoming = pd.DataFrame({'x': [5.], 'constant': [7.], 'sparse': [np.nan]})
    before = processor.to_state()
    output = processor.transform_inference(incoming, expected_state_hash=processor.state_hash)
    np.testing.assert_array_equal(output.to_numpy(), [[3., 0., 0.]])
    assert processor.to_state() == before
    with pytest.raises(SchemaError, match='Frozen preprocessing identity'):
        processor.transform_inference(incoming, expected_state_hash='other-model')
    with pytest.raises(SchemaError):
        processor.transform(incoming)


@pytest.mark.parametrize("role", ["validation", "test", "holdout"])
def test_only_training_role(dataset, role):
    with pytest.raises(SchemaError, match="role=train"):
        fit(dataset, role=role)


@pytest.mark.parametrize("changes", [
    {"mature_label_boundary": "2024-01-03"},
    {"mature_label_boundary": "2024-01-11"},
    {"decision_cutoff": "2024-01-02", "mature_label_boundary": "2024-01-02"},
    {"training_keys": pd.DataFrame({"date": pd.to_datetime(["2024-02-01"]), "symbol": ["A"]})},
])
def test_maturity_rejection(dataset, changes):
    with pytest.raises(SchemaError):
        fit(dataset, **changes)


def test_missing_and_nonfinite_training_rejected(dataset):
    dataset.loc[:1, "x"] = [np.nan, np.inf]
    with pytest.raises(SchemaError, match="All-missing"):
        fit(dataset)


def test_missing_label_rejected(dataset):
    dataset.loc[0, "exit_date"] = pd.NaT
    with pytest.raises(SchemaError, match="maturity"):
        fit(dataset)


def test_roundtrip_and_pins(dataset, tmp_path):
    processor = fit(dataset)
    path = tmp_path / "processor.json"
    processor.save(path)
    pins = dict(expected_dataset_identity_hash=processor.dataset_identity_hash,
                expected_training_key_hash=processor.training_key_hash)
    restored = TrainFittedPreprocessor.load(path, **pins)
    assert restored == processor
    assert restored.state_hash == processor.state_hash
    pd.testing.assert_frame_equal(restored.transform(dataset), processor.transform(dataset))
    for field in pins:
        wrong = {**pins, field: "wrong"}
        with pytest.raises(SchemaError, match="identity mismatch"):
            TrainFittedPreprocessor.load(path, **wrong)
    state = processor.to_state()
    state["means"][0] += 1
    with pytest.raises(SchemaError, match="checksum"):
        TrainFittedPreprocessor.from_state(state, **pins)


def test_transform_pin_and_training_key_order(dataset):
    keys = dataset.loc[:1, ["date", "symbol"]]
    assert fit(dataset).training_key_hash == fit(dataset, training_keys=keys.iloc[::-1]).training_key_hash
    processor = fit(dataset)
    dataset.attrs[IDENTITY_ATTR] = seal({"dataset": "other"})
    with pytest.raises(SchemaError, match="identity mismatch"):
        processor.transform(dataset)
