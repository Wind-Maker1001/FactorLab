from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from factorlab.models.ensemble import EnsembleDefinition, EnsembleMember, fuse_predictions
from factorlab.models.receipts import PredictionReceipt
from tests.research.test_prediction_receipts import receipt


def definition(method="score", **kwargs):
    return EnsembleDefinition(**(dict(name="frozen", version="1", members=(
        EnsembleMember("a", .25), EnsembleMember("b", .75)), method=method,
        minimum_members=2, minimum_security_coverage=1.0, minimum_cross_section=2) | kwargs))


def fuse(d, a, b):
    return fuse_predictions(d, {"a": a, "b": b}, universe=a.predictions[["date", "symbol"]],
        experiment_id="fusion-experiment", window_id="fusion-window")


def test_fixed_weight_direction_and_attribution():
    d = definition(members=(EnsembleMember("a", .25, -1), EnsembleMember("b", .75)))
    result = fuse(d, receipt(), receipt(scores=(4, 2, 0), model_id="other"))
    np.testing.assert_allclose(result.predictions.score, [2.75, 1, -.75])
    attributed = result.contributions.groupby(["date", "symbol"]).contribution.sum()
    np.testing.assert_allclose(attributed, result.predictions.score)
    assert result.receipt.provenance.training_data_id
    assert result.receipt.provenance.score_semantics.endswith("not_expected_return")


@pytest.mark.parametrize("method", ["score", "zscore", "rank"])
@pytest.mark.parametrize("direction", [1, -1])
def test_single_member_identity(method, direction):
    a = receipt()
    d = definition(method, members=(EnsembleMember("a", 1, direction),), minimum_members=1)
    result = fuse_predictions(d, {"a": a}, universe=a.predictions[["date", "symbol"]],
        experiment_id="e", window_id="w")
    np.testing.assert_array_equal(result.predictions.score, a.predictions.score * direction)
    assert result.receipt.provenance.score_semantics == ("reversed_" if direction == -1 else "") + a.provenance.score_semantics


def test_alignment_and_input_mapping_permutations():
    a, b = receipt(), receipt(scores=(6, 4, 2), model_id="other")
    d = definition("rank")
    baseline = fuse(d, a, b)
    shuffled = PredictionReceipt(b.provenance, b.predictions.iloc[::-1])
    alternative = fuse_predictions(d, {"b": shuffled, "a": a},
        universe=a.predictions[["date", "symbol"]].iloc[::-1], experiment_id="e", window_id="w")
    np.testing.assert_array_equal(baseline.predictions.score, alternative.predictions.score)
    reversed_definition = replace(d, members=tuple(reversed(d.members)))
    np.testing.assert_allclose(fuse(reversed_definition, a, b).predictions.score, baseline.predictions.score)


def test_average_ranks_and_population_standardization():
    a, b = receipt(scores=(1, 1, 3)), receipt(scores=(3, 2, 1), model_id="other")
    ranked = fuse(definition("rank"), a, b)
    np.testing.assert_allclose(ranked.predictions.score, [.25 * .5 + .75, .25 * .5 + .75 * 2/3, .25 + .75/3])
    standardized = fuse(definition("zscore"), receipt(), b)
    np.testing.assert_allclose(standardized.predictions.score, [np.sqrt(1.5)/2, 0, -np.sqrt(1.5)/2])


def test_strict_support_is_intersection_without_renormalization():
    result = fuse(definition(minimum_security_coverage=2/3), receipt(), receipt(scores=(6, np.nan, 2), model_id="other"))
    np.testing.assert_allclose(result.predictions.score, [4.75, np.nan, 2.25], equal_nan=True)
    absent = result.contributions[result.contributions.symbol.eq("B")]
    assert absent.effective_weight.eq(0).all()
    assert result.coverage.supported_securities.iloc[0] == 2
    blocked = fuse(definition(), receipt(), receipt(scores=(6, np.nan, 2), model_id="other"))
    assert blocked.predictions.score.isna().all()
    assert blocked.coverage.reason.iloc[0] == "INSUFFICIENT_COVERAGE"


def test_explicit_renormalization_retains_effective_weights():
    result = fuse(definition(missing_policy="renormalize", minimum_members=1),
        receipt(), receipt(scores=(6, np.nan, 2), model_id="other"))
    np.testing.assert_allclose(result.predictions.score, [4.75, 2, 2.25])
    row = result.contributions.query("symbol == 'B' and member_id == 'a'").iloc[0]
    assert row.declared_weight == .25 and row.effective_weight == 1


@pytest.mark.parametrize("method", ["zscore", "rank"])
def test_constant_and_all_missing_are_explicit(method):
    result = fuse(definition(method), receipt(scores=(1, 1, 1)), receipt(model_id="other"))
    assert result.predictions.status.eq("UNAVAILABLE").all()
    assert result.coverage.reason.iloc[0] == "DEGENERATE_CROSS_SECTION"
    missing = fuse(definition(), receipt(scores=(np.nan,) * 3), receipt(model_id="other"))
    assert missing.predictions.score.isna().all()
    assert missing.coverage.coverage.iloc[0] == 0


def test_no_silent_weight_or_membership_changes():
    with pytest.raises(ValueError, match="summing"):
        definition(members=(EnsembleMember("a", 1), EnsembleMember("b", 1)))
    with pytest.raises(ValueError, match="membership"):
        fuse_predictions(definition(), {"a": receipt()}, universe=receipt().predictions,
            experiment_id="e", window_id="w")
    with pytest.raises(ValueError, match="semantics"):
        fuse(definition(), receipt(), receipt(score_semantics="different"))


def test_definition_reload_pins_members_weights_and_policy(tmp_path):
    original = definition("rank")
    path = tmp_path / "ensemble.json"
    original.save(path)
    assert EnsembleDefinition.load(path, expected_id=original.definition_id) == original
    with pytest.raises(ValueError, match="identity"):
        EnsembleDefinition.load(path, expected_id="different")


def test_fusion_preserves_validation_selection_maturity():
    result = fuse(definition(), receipt(selection_used=True, selection_label_exit="2023-01-02"),
                  receipt(model_id="other"))
    assert result.receipt.provenance.selection_used
    assert result.receipt.provenance.selection_label_exit == "2023-01-02"
