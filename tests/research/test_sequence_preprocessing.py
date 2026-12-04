"""Sequence preprocessing uses observations, not overlapping window frequency."""
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from factorlab.dataset.identity import seal
from factorlab.dataset.preprocessing import SequenceFittedPreprocessor
from factorlab.dataset.sampling import InputBatch
from factorlab.errors import SchemaError


def batches():
    dates = pd.date_range("2024-01-01", periods=3)
    keys = pd.MultiIndex.from_tuples([(dates[1], "A"), (dates[2], "A")],
                                     names=["date", "symbol"])
    values = np.array([[[1., 7.], [3., 7.]], [[3., 7.], [9., 7.]]])
    history = np.array([[dates[0], dates[1]], [dates[1], dates[2]]],
                       dtype="datetime64[ns]")
    batch = InputBatch(values, np.ones_like(values, dtype=bool), keys, history, "train")
    return [replace(batch, values=values[i:i+1], mask=batch.mask[i:i+1],
                    keys=keys[i:i+1], history_dates=history[i:i+1]) for i in range(2)]


def fit(parts):
    keys = pd.DataFrame({"date": pd.date_range("2024-01-02", periods=2),
                         "symbol": ["A", "A"], "exit_date": pd.Timestamp("2024-01-04")})
    return SequenceFittedPreprocessor.fit(iter(parts), dataset_identity=seal({"dataset": "x"}),
        training_keys=keys, features=["x", "constant"],
        decision_cutoff="2024-01-05", mature_label_boundary="2024-01-04")


def test_unique_observations_order_and_roundtrip(tmp_path):
    parts = batches()
    processor = fit(parts)
    assert processor.means == (13 / 3, 7.)
    assert processor.scales == (np.std([1., 3., 9.]), 1.)
    assert fit(list(reversed(parts))).to_state() == processor.to_state()
    assert fit(parts + parts).to_state() == processor.to_state()
    path = tmp_path / "processor.json"
    processor.save(path)
    loaded = SequenceFittedPreprocessor.load(path,
        expected_dataset_identity_hash=processor.dataset_identity_hash,
        expected_training_key_hash=processor.training_key_hash)
    np.testing.assert_array_equal(loaded.transform(parts[0], dataset_identity=seal({"dataset": "x"})),
                                  processor.transform_batch(parts[0]))
    with pytest.raises(SchemaError, match="identity mismatch"):
        SequenceFittedPreprocessor.load(path, expected_dataset_identity_hash="wrong",
                                       expected_training_key_hash=processor.training_key_hash)
    state = processor.to_state()
    state.pop("identity_hash")
    state["aggregation_policy"] = "WINDOW_OCCURRENCES"
    with pytest.raises(SchemaError, match="Invalid sequence"):
        SequenceFittedPreprocessor.from_state(seal(state),
            expected_dataset_identity_hash=processor.dataset_identity_hash,
            expected_training_key_hash=processor.training_key_hash)


def test_occurrence_masks_and_preservation():
    parts = batches()
    mask = parts[0].mask.copy()
    mask[0, 1, 0] = False
    parts[0] = replace(parts[0], mask=mask)
    processor = fit(parts)
    assert processor.means[0] == 13 / 3  # Later legal occurrence still contributes.
    original = parts[0].values.copy()
    result = processor.transform_batch(parts[0])
    assert result.shape == (1, 2, 4)
    assert result[0, 1, 0] == result[0, 1, 2] == 0
    np.testing.assert_array_equal(result[..., 2:], mask)
    np.testing.assert_array_equal(parts[0].values, original)
    assert parts[0].mask is mask


def test_all_missing_constant_and_local_interface():
    part = batches()[0]
    processor = SequenceFittedPreprocessor.fit_batch(part, features=["x", "constant"])
    assert processor.scales == (1., 1.)
    mask = part.mask.copy()
    mask[..., 0] = False
    with pytest.raises(SchemaError, match="All-missing"):
        SequenceFittedPreprocessor.fit_batch(replace(part, mask=mask), features=["x", "constant"])
    with pytest.raises(SchemaError, match="no governed state"):
        processor.to_state()


def test_availability_conflicts_roles_and_maturity():
    parts = batches()
    values = parts[0].values.copy()
    values[0, 1, 0] = 999
    mask = parts[0].mask.copy()
    mask[0, 1, 0] = False
    # Unavailable occurrence neither pollutes statistics nor leaks at transform.
    unavailable = replace(parts[0], values=values, mask=mask)
    assert fit([unavailable, parts[1]]).means[0] == 13 / 3
    with pytest.raises(SchemaError, match="Conflicting"):
        fit([replace(parts[0], values=values), parts[1]])
    with pytest.raises(SchemaError, match="role=train"):
        fit([replace(parts[0], role="validation"), parts[1]])
    with pytest.raises(SchemaError, match="cover all"):
        fit(parts[:1])
    history = parts[0].history_dates.copy()
    history[0, 0] = np.datetime64("2024-02-01")
    with pytest.raises(SchemaError, match="legal history"):
        fit([replace(parts[0], history_dates=history), parts[1]])
    with pytest.raises(SchemaError, match="maturity"):
        SequenceFittedPreprocessor.fit(parts, dataset_identity=seal({"dataset": "x"}),
            training_keys=pd.DataFrame({"date": [pd.Timestamp("2024-01-02")],
                "symbol": ["A"], "exit_date": [pd.Timestamp("2024-02-01")]}),
            features=["x", "constant"], decision_cutoff="2024-01-05",
            mature_label_boundary="2024-01-04")
