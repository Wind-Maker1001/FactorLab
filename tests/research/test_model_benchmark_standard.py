import numpy as np
import pandas as pd

from factorlab.dataset.sampling import HistorySampler
from factorlab.research.model_benchmark.standard_audit import (
    definitions, differential, requirement, support_metadata,
)


def test_yahoo_subsets_exclude_transitive_vwap_and_preserve_order():
    for subset, count, excluded in (("Alpha158157", 157, 1), ("Alpha360300", 300, 60)):
        metadata = support_metadata(subset)
        assert len(definitions(subset)) == count
        assert len(metadata["excluded"]) == excluded
        assert all("vwap" not in d.input_fields for d in definitions(subset))
        assert requirement(subset).ordered_columns == tuple(d.name for d in definitions(subset))
        assert metadata["status"] == "DRAFT"
        assert not metadata["candidate_frozen"]
        assert any("volume" in d.input_fields for d in definitions(subset))


def test_differential_separates_missing_and_finite_calculation():
    rows = differential(np.array([[1.], [np.nan], [np.inf], [4.]]),
                        np.array([[1.], [2.], [np.nan], [5.]]), ["x"])
    assert rows[0]["joint_finite"] == 2
    assert rows[0]["finite_mask_mismatch"] == 1
    assert rows[0]["nan_mask_mismatch"] == 2
    assert rows[0]["positive_inf_mismatch"] == 1
    assert rows[0]["outside_tolerance"] == 1


def test_future_sequence_uses_calendar_masks_without_imputation():
    req = requirement("Alpha360300", sequence_length=3)
    dates = pd.bdate_range("2020-01-01", periods=3)
    frame = pd.DataFrame({name: [1., np.inf] for name in req.ordered_columns})
    frame["date"] = dates[[0, 2]]
    frame["symbol"] = "A"
    batch = HistorySampler(frame, calendar=dates, requirement=req).sample([(dates[2], "A")], role="train")
    assert batch.values.shape == (1, 3, 300)
    assert batch.mask[0, 0].all()
    assert not batch.mask[0, 1:].any()
    assert np.isnan(batch.values[0, 1:]).all()
