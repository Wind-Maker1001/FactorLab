import pandas as pd
import pytest

from factorlab.validation.walk_forward import WalkForwardResult
from tests.research.test_prediction_receipts import provenance


def test_completed_stages_bind_roles_and_both_maturity_boundaries():
    scores = pd.DataFrame(dict(date=["2023-01-03"], symbol=["A"], score=[1.], fold=[0]))
    diagnostics = pd.concat([scores.assign(stage="TRAIN_IN_SAMPLE"),
                             scores.assign(stage="VALIDATION_SELECTION")], ignore_index=True)
    summary = pd.DataFrame(dict(fold=[0], train_max_exit_date=["2022-12-30"],
                                validation_max_exit_date=["2023-01-02"]))
    result = WalkForwardResult(scores, summary, pd.DataFrame(), pd.DataFrame(), (),
                               diagnostic_predictions=diagnostics)
    mapping = {(0, role): provenance(role=role, selection_used=True,
        selection_label_exit="2023-01-02") for role in ("train", "validation", "test")}
    receipts = result.prediction_receipts(mapping)
    assert {r.provenance.role for r in receipts} == {"train", "validation", "test"}
    assert all(r.predictions.generated_at.isna().all() for r in receipts)
    assert all(r.source_ids for r in receipts)
    mapping[(0, "test")] = provenance(role="test")
    with pytest.raises(ValueError, match="maturity"):
        result.prediction_receipts(mapping)
