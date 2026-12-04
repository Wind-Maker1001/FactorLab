"""Frozen ensemble diagnostics retain ties, missing rows and undefined days."""
import json

import numpy as np
import pandas as pd
import pytest

from factorlab.evaluation.research import EvaluationContext, ResearchEvaluation
from factorlab.models.ensemble import EnsembleDefinition, EnsembleMember, fuse_predictions
from factorlab.models.receipts import PredictionProvenance, PredictionReceipt


def fixture():
    dates = pd.to_datetime(["2024-01-08", "2024-01-09", "2024-01-10"])
    universe = pd.MultiIndex.from_product([dates, list("ABCD")], names=["date", "symbol"]).to_frame(index=False)
    def receipt(name, values):
        provenance = PredictionProvenance(name, "impl", name, "train", "features", "data",
            "2024-01-01", None, None, "2024-01-01", "test", "score", "SYNTHETIC", "experiment", "window")
        frame = universe.assign(score=values)
        frame["status"] = np.where(frame.score.notna(), "AVAILABLE", "MISSING")
        frame["generated_at"] = None
        frame["available_at"] = None
        return PredictionReceipt(provenance, frame)
    members = {"a": receipt("a", [1., 1., 3., 4., 2., 2., 2., 2., np.nan, 2., 3., 4.]),
               "b": receipt("b", [-1., -2., -3., -4., -1., -2., -3., -4., -1., np.nan, -3., -4.])}
    definition = EnsembleDefinition("fusion", "v1", (EnsembleMember("a", .5), EnsembleMember("b", .5, -1)),
                                    "score", 2, .5, 2)
    result = fuse_predictions(definition, members, universe=universe, experiment_id="experiment", window_id="window")
    labels = universe.assign(target=[1., 2., 3., 4.] * 3)
    folds = pd.DataFrame([dict(fold="first", train_end="2024-01-02", label_end="2024-01-01",
        validation_start="2024-01-03", validation_end="2024-01-04", test_start="2024-01-08", test_end="2024-01-10"),
        dict(fold="second", train_end="2024-01-02", label_end="2024-01-01",
        validation_start="2024-01-03", validation_end="2024-01-04", test_start="2024-01-10", test_end="2024-01-11")])
    context = EvaluationContext("data", "universe", "target", "labels", "benchmark",
                                tuple(d.strftime("%Y-%m-%d") for d in dates), 1)
    return ResearchEvaluation(context), result, members, labels, folds


def test_ties_constant_missing_and_direction():
    evaluation, result, members, labels, folds = fixture()
    report = evaluation.ensemble("diagnostics", result, members, labels=labels, folds=folds)
    ties = report.tables["ties"].query("model == 'a'").reset_index(drop=True)
    assert ties.tie_fraction.tolist() == [.5, 1., 0.]
    assert ties.excess_duplicates.tolist() == [1, 3, 0]
    daily = report.tables["daily"].query("model == 'a'").reset_index(drop=True)
    assert pd.isna(daily.loc[1, "prediction_ic"])
    assert daily.loc[2, "universe_size"] == 4
    assert daily.loc[2, "scored_observations"] == 3
    pair = report.tables["correlations"].query("left == 'a' and right == 'b'").reset_index(drop=True)
    assert pair.paired_observations.tolist() == [4, 4, 2]
    assert pair.loc[0, "score_correlation"] > 0
    assert pd.isna(pair.loc[1, "score_correlation"])
    assert pair.loc[2, "mean_absolute_rank_disagreement"] == 0
    assert len(report.tables["scores"]) == 12
    assert report.tables["daily"].query("model == 'fusion'").iloc[2].score_coverage == .5
    effective = report.tables["effective_members"]
    assert effective.effective_members.tolist()[-4:] == [0, 0, 2, 2]
    assert effective.effective_member_count.iloc[-1] == 2
    json.dumps(report.to_dict(), allow_nan=False)


def test_window_metrics_reuse_predictions():
    evaluation, result, members, labels, folds = fixture()
    report = evaluation.ensemble("diagnostics", result, members, labels=labels, folds=folds)
    frame = labels.merge(members["a"].predictions[["date", "symbol", "score"]], on=["date", "symbol"])
    frame["fold"] = np.where(frame.date.lt(pd.Timestamp("2024-01-10")), "first", "second")
    direct = evaluation.predictions("a", frame, folds=folds)
    pd.testing.assert_frame_equal(report.tables["daily"].query("model == 'a'").drop(columns="model").reset_index(drop=True), direct.tables["daily"])
    windows = report.tables["window_stability"].query("diagnostic == 'ties' and model == 'a' and metric == 'tie_fraction'")
    assert windows.set_index("fold").loc["first", "mean"] == .75
    assert windows.set_index("fold").loc["first", "calendar_dates"] == 2
    assert set(report.tables["summary"].query("scope == 'FOLD'").period) == {"first", "second"}


def test_member_identity_and_fold_audit():
    evaluation, result, members, labels, folds = fixture()
    with pytest.raises(ValueError, match="membership"):
        evaluation.ensemble("bad", result, {"a": members["a"]}, labels=labels, folds=folds)
    folds.loc[0, "label_end"] = "2024-01-07"
    with pytest.raises(ValueError, match="unsafe"):
        evaluation.ensemble("bad", result, members, labels=labels, folds=folds)
