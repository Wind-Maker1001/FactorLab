"""Search-family receipts and typed evaluation regressions."""
from dataclasses import replace
import json

import numpy as np
import pandas as pd
import pytest

from factorlab.evaluation.overfitting import SearchEvidence
from factorlab.evaluation.research import EvaluationContext, ResearchEvaluation


def fixture():
    dates = pd.date_range("2020-01-01", periods=120)
    context = EvaluationContext(dataset_id="sample", universe_id="fixed", label="return",
        label_id="net", benchmark_id="cash", calendar=tuple(dates.strftime("%Y-%m-%d")),
        holding_days=1, periods_per_year=365)
    panel = pd.DataFrame(np.random.default_rng(7).normal(0.001, 0.01, (120, 3)), index=dates,
                         columns=["a", "b", "c"])
    search = SearchEvidence(search_id="fixed-search", scope="three fixed candidate policies",
        return_definition="daily simple net account returns", cost_definition="fees already deducted",
        window_id="historical", window_role="TEST", candidates=tuple(
            {"candidate_id": c, "selectable": True, "status": "COMPLETED"} for c in panel),
        source_receipts={"source": "fixed synthetic seed 7"})
    return ResearchEvaluation(context), panel, search


def test_complete_family_and_strict_json():
    evaluator, panel, search = fixture()
    result = evaluator.overfitting("family", panel, search=search, partitions=4, benchmark_sharpe=.01)
    assert result.metrics["pbo"].status == "OK"
    assert result.metadata["actual_trials"] == 3
    assert len(result.tables["cscv_splits"]) == 6
    assert set(result.tables["dsr_sensitivity"].scenario) == {"actual_search_count", "spectral_heuristic"}
    assert result.tables["haircuts"].family_size.eq(3).all()
    json.dumps(result.to_dict(), allow_nan=False)


def test_unfinished_trial_preserves_denominator_and_blocks_full_matrix():
    evaluator, panel, search = fixture()
    records = search.candidates + ({"candidate_id": "failed", "selectable": True,
                                    "status": "FAILED", "reason": "simulation failed"},)
    result = evaluator.overfitting("incomplete", panel, search=replace(search, candidates=records), partitions=4)
    assert result.metadata["actual_trials"] == 4
    assert result.metrics["pbo"].status == "NOT_COMPUTABLE"
    assert result.metrics["a:psr"].status == "OK"
    assert result.metrics["a:dsr"].status == "NOT_COMPUTABLE"
    assert result.tables["haircuts"].family_size.eq(4).all()
    assert len(result.tables["candidates"]) == 4
    json.dumps(result.to_dict(), allow_nan=False)


@pytest.mark.parametrize("missing", [np.nan, np.inf])
def test_no_automatic_row_or_candidate_deletion(missing):
    evaluator, panel, search = fixture()
    panel.iloc[3, 0] = missing
    result = evaluator.overfitting("missing", panel, search=search, partitions=4)
    assert result.metrics["pbo"].status == "NOT_COMPUTABLE"
    assert result.metrics["a:psr"].status == "NOT_COMPUTABLE"
    assert result.metrics["b:psr"].status == "OK"
    assert len(result.tables["daily"]) == 120
    # Infinite raw evidence belongs in a table, never in scalar JSON metadata.
    json.dumps(result.to_dict(), allow_nan=False)


def test_winner_only_panel_does_not_become_complete_search():
    evaluator, panel, search = fixture()
    result = evaluator.overfitting("winner", panel[["a"]], search=search, partitions=4)
    assert result.metrics["pbo"].status == "NOT_COMPUTABLE"
    assert result.metadata["actual_trials"] == 3
    assert len(result.tables["candidates"]) == 3


def test_controls_not_strategy_trials_and_receipt_changes():
    evaluator, panel, search = fixture()
    control = {"candidate_id": "control", "selectable": False, "status": "COMPLETED"}
    expanded = replace(search, candidates=search.candidates + (control,))
    result = evaluator.overfitting("controls", panel.assign(control=0.0), search=expanded, partitions=4)
    assert result.metadata["actual_trials"] == 3
    assert result.metrics["pbo"].status == "OK"
    changed = panel.copy()
    changed.iloc[0, 0] += .01
    other = evaluator.overfitting("changed", changed, search=search, partitions=4)
    assert result.receipts["returns"] != other.receipts["returns"]


def test_bad_search_and_calendar_are_rejected():
    evaluator, panel, search = fixture()
    with pytest.raises(ValueError, match="basis"):
        replace(search, external_effective_trials=2)
    with pytest.raises(ValueError, match="unique"):
        replace(search, candidates=search.candidates * 2)
    with pytest.raises(ValueError, match="calendar"):
        evaluator.overfitting("short", panel.iloc[1:], search=search)
    with pytest.raises(ValueError, match="declared"):
        evaluator.overfitting("unknown", panel.rename(columns={"a": "undeclared"}), search=search)


def test_external_sensitivity_separate_from_actual_trials():
    evaluator, panel, search = fixture()
    result = evaluator.overfitting("external", panel, search=replace(search,
        external_effective_trials=2, external_effective_trials_basis="independent research calibration"), partitions=4)
    table = result.tables["dsr_sensitivity"]
    assert table.loc[table.scenario == "actual_search_count", "trial_count"].eq(3).all()
    assert table.loc[table.scenario == "external_effective_count", "trial_count"].eq(2).all()


def test_family_haircut_remains_finite_after_pvalue_underflow():
    evaluator, panel, search = fixture()
    panel = panel + 1.0
    result = evaluator.overfitting("extreme", panel, search=search, partitions=4)
    table = result.tables["haircuts"]
    assert table.family_bhy_p.eq(0).all()
    assert np.isfinite(table.family_bhy_sharpe).all()
    assert (table.family_bhy_sharpe > 10).all()
    assert (table.family_bhy_log_p < -1000).all()
    json.dumps(result.to_dict(), allow_nan=False)


def test_single_declared_trial_has_dsr_but_no_pbo():
    evaluator, panel, search = fixture()
    single = replace(search, candidates=search.candidates[:1])
    result = evaluator.overfitting("single", panel[["a"]], search=single, partitions=4)
    assert result.metrics["a:dsr"].status == "OK"
    assert result.metrics["a:dsr"].value == pytest.approx(result.metrics["a:psr"].value)
    assert result.metrics["pbo"].status == "NOT_COMPUTABLE"


def test_risk_free_subtraction_applies_to_cscv_too():
    from factorlab.metrics.overfitting import cscv_pbo

    evaluator, panel, search = fixture()
    context = replace(evaluator.context, risk_free_rate=.15)
    result = ResearchEvaluation(context).overfitting("rf", panel, search=search, partitions=4)
    excess = panel.to_numpy() - ((1.15 ** (1 / 365)) - 1)
    assert result.metrics["pbo"].value == pytest.approx(cscv_pbo(excess, partitions=4).pbo)
