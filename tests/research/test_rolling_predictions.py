from dataclasses import replace

import pandas as pd
import pytest

from factorlab.models.receipts import PredictionProvenance, PredictionReceipt, REUSE
from factorlab.models.rolling import RollingDefinition, assemble_rolling


DATE = "2024-01-10"
DECISION = "2024-01-10T09:00:00Z"


def receipt(name="old", *, clock="2024-01-09T10:00:00Z", symbols=("A", "B"),
            score=1., **changes):
    provenance = PredictionProvenance(
        model_id=name, implementation_id="implementation", artifact_id=name,
        training_data_id="training", feature_id="features", prediction_data_id="prediction",
        training_cutoff="2024-01-08", training_completed_at=clock,
        artifact_available_at=clock, max_label_exit="2024-01-08", role="test",
        score_semantics="ranking", qualification="CAUSAL", experiment_id="experiment", window_id=name)
    provenance = replace(provenance, **changes)
    rows = pd.DataFrame([dict(date=DATE, symbol=symbol, score=score, status="AVAILABLE",
                             generated_at=clock, available_at=clock) for symbol in symbols])
    return PredictionReceipt(provenance, rows)


def roll(candidates, definition=None):
    return assemble_rolling(candidates, definition=definition or RollingDefinition(),
                            decisions=pd.DataFrame([dict(date=DATE, decision_at=DECISION)]),
                            expected_universe=pd.DataFrame([dict(date=DATE, symbol=s) for s in ("A", "B")]))


def test_latest_is_model_level_and_missing_security_never_backfilled():
    old = receipt()
    new = receipt("new", clock="2024-01-10T08:00:00Z", symbols=("A",), score=2.)
    result = roll([old, new])
    assert result.predictions.receipt_id.tolist() == [new.receipt_id, new.receipt_id]
    assert result.predictions.score.iloc[0] == 2.
    assert pd.isna(result.predictions.score.iloc[1])
    assert result.coverage.gap_reason.tolist() == [None, "missing_selected_security"]
    assert result.candidates.selected.tolist().count(True) == 1
    assert result.receipts[0].provenance == new.provenance
    assert result.receipts[0].source_ids == (new.receipt_id,)


def test_selected_model_with_no_available_scores_does_not_fall_back():
    old = receipt()
    new = receipt("new", clock=DECISION)
    rows = new.predictions
    rows["score"] = float("nan")
    rows["status"] = "FAILED"
    rows["generated_at"] = None
    rows["available_at"] = None
    failed = PredictionReceipt(new.provenance, rows)
    result = roll([old, failed])
    assert result.predictions.receipt_id.eq(failed.receipt_id).all()
    assert result.coverage.gap_reason.eq("selected_failed").all()


def test_future_models_cannot_change_past_selection():
    old = receipt()
    future = receipt("future", clock="2024-01-11T08:00:00Z")
    pd.testing.assert_frame_equal(roll([old]).predictions, roll([future, old]).predictions)
    assert len(roll([old, future]).candidates) == 2


@pytest.mark.parametrize("change,reason", [
    ({"role": "validation"}, "ineligible_role"),
    ({"role": "train"}, "ineligible_role"),
    ({"max_label_exit": None}, "unknown_label_maturity"),
    ({"training_cutoff": DATE, "max_label_exit": DATE}, "labels_not_mature"),
    ({"training_cutoff": DATE}, "training_cutoff_not_before_target"),
    ({"training_completed_at": None}, "unknown_training_completed_at"),
    ({"artifact_available_at": None}, "unknown_artifact_available_at"),
    ({"qualification": REUSE}, "historical_reuse_not_live"),
])
def test_causal_admission(change, reason):
    result = roll([receipt(**change)])
    assert reason in result.candidates.exclusion_reasons.iloc[0]
    assert result.coverage.gap_reason.eq("no_eligible_model").all()


@pytest.mark.parametrize("field", ["generated_at", "available_at"])
@pytest.mark.parametrize("clock", [None, "2024-01-10T09:00:01Z"])
def test_prediction_clock_required_by_decision(field, clock):
    source = receipt()
    rows = source.predictions
    rows[field] = clock
    if field == "generated_at" and clock:
        rows["available_at"] = clock
    result = roll([PredictionReceipt(source.provenance, rows)])
    assert not result.candidates.eligible.iloc[0]


def test_exact_clock_boundary_is_admitted_and_tie_is_stable():
    a = receipt("a", clock=DECISION)
    b = receipt("b", clock=DECISION)
    expected = max((a, b), key=lambda value: (value.provenance.artifact_id,
        value.provenance.model_id, value.provenance.window_id)).receipt_id
    assert roll([a, b]).predictions.receipt_id.eq(expected).all()
    pd.testing.assert_frame_equal(roll([a, b]).predictions, roll([b, a]).predictions)


def test_explicit_window_overrides_latest_without_bypassing_admission():
    old, new = receipt(), receipt("new", clock=DECISION)
    definition = RollingDefinition(rule="explicit_target_window", target_windows=((DATE, "old"),))
    result = roll([new, old], definition)
    assert result.predictions.receipt_id.eq(old.receipt_id).all()
    assert "wrong_target_window" in result.candidates.loc[
        result.candidates.receipt_id.eq(new.receipt_id), "exclusion_reasons"].iloc[0]


def test_replay_requires_opt_in_and_never_upgrades_qualification():
    source = receipt(qualification=REUSE, training_completed_at=None, artifact_available_at=None)
    rows = source.predictions
    rows["generated_at"] = None
    rows["available_at"] = None
    rows["replay_available_at"] = DECISION
    historical = PredictionReceipt(source.provenance, rows)
    assert not roll([historical]).candidates.eligible.iloc[0]
    result = roll([historical], RollingDefinition(mode="historical_replay"))
    assert result.predictions.qualification.eq(REUSE).all()
    assert result.predictions.available_at.isna().all()
    assert result.predictions.replay_available_at.notna().all()
    assert result.receipts[0].provenance.qualification == REUSE
    assert not roll([receipt()], RollingDefinition(mode="historical_replay")).candidates.eligible.iloc[0]


def test_replay_late_simulated_availability_is_excluded():
    source = receipt(qualification=REUSE)
    rows = source.predictions
    rows["replay_available_at"] = "2024-01-10T09:00:01Z"
    result = roll([PredictionReceipt(source.provenance, rows)], RollingDefinition(mode="historical_replay"))
    assert "replay_available_at_after_decision" in result.candidates.exclusion_reasons.iloc[0]


def test_schedule_and_explicit_mapping_must_be_complete():
    with pytest.raises(ValueError, match="every decision"):
        roll([receipt()], RollingDefinition(rule="explicit_target_window", target_windows=(("2024-01-11", "old"),)))
    with pytest.raises(ValueError, match="timezone-aware"):
        assemble_rolling([], definition=RollingDefinition(),
                         decisions=pd.DataFrame([dict(date=DATE, decision_at=DATE)]),
                         expected_universe=pd.DataFrame([dict(date=DATE, symbol="A")]))


def test_empty_candidate_pool_exposes_full_universe():
    result = roll([])
    assert len(result.coverage) == 2
    assert result.coverage.gap_reason.eq("no_eligible_model").all()
    assert result.candidates.empty


def test_future_rows_do_not_change_model_tiebreak():
    a, b = receipt("a", clock=DECISION), receipt("b", clock=DECISION)
    future_rows = a.predictions.copy()
    future_rows["date"] = pd.Timestamp("2024-02-01")
    extended = PredictionReceipt(a.provenance, pd.concat([a.predictions, future_rows]))
    before, after = roll([a, b]).predictions, roll([extended, b]).predictions
    pd.testing.assert_frame_equal(before[["date", "symbol", "model_id", "score"]],
                                  after[["date", "symbol", "model_id", "score"]])


@pytest.mark.parametrize("maturity,reason", [(None, "unknown_selection_label_maturity"),
    (DATE, "selection_labels_not_mature")])
def test_validation_selection_maturity_is_not_fitting_maturity(maturity, reason):
    source = receipt(selection_used=True, selection_label_exit=maturity)
    result = roll([source])
    assert reason in result.candidates.exclusion_reasons.iloc[0]
    mature = receipt(selection_used=True, selection_label_exit="2024-01-09")
    assert roll([mature]).candidates.eligible.iloc[0]
