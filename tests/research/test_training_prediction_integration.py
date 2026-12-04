"""Training-v1/neural-v1 artifacts enter the existing prediction contract."""
from dataclasses import asdict, replace
from datetime import datetime, timezone
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from factorlab.dataset.identity import file_hash, frame_hash, json_hash
from factorlab.models.base import ResearchModel
from factorlab.models.ensemble import EnsembleDefinition, EnsembleMember, fuse_predictions
from factorlab.models.factory import FeatureRef, ModelSpec
from factorlab.models.receipts import PredictionProvenance, REUSE, receipt_from_scores
from factorlab.models.rolling import RollingDefinition, assemble_rolling
from factorlab.validation.walk_forward import WalkForwardRunner
from tests.research.test_neural_walk_forward import _runner, _source
from tests.research.test_partitioned_walk_forward import bundle, assert_results_equal


@pytest.fixture(scope="module")
def trained_predictions(tmp_path_factory):
    pytest.importorskip("torch")
    calendar, source = _source()
    source = source.loc[source.date <= "2020-03-31"].copy()
    calendar = calendar[calendar <= "2020-03-31"]
    frame = source.loc[source.date >= "2020-01-01"].copy()
    outputs = {}
    for kind in ("ridge", "lightgbm", "xgboost", "mlp", "gru"):
        runner = _runner(kind if kind in {"mlp", "gru"} else "mlp")
        if kind not in {"mlp", "gru"}:
            parameters = {} if kind == "ridge" else {"n_estimators": 3}
            if kind == "lightgbm":
                parameters["min_child_samples"] = 2
            spec = ModelSpec(kind, "training-v1", parameters,
                (FeatureRef.legacy("signal"),), 7, 1, "research_v2")
            runner = WalkForwardRunner(runner.splitter, model_name=kind,
                model_specs=[spec], feature_names=["signal"], target_col="target", top_k=1)
        runner.model_directory = tmp_path_factory.mktemp(kind)
        result = runner.run(frame, calendar=calendar,
            history_source=source, history_calendar=calendar)
        path, = result.model_paths
        if kind in {"mlp", "gru"}:
            from factorlab.models.neural import MLPResearchModel, GRUResearchModel
            model = {"mlp": MLPResearchModel, "gru": GRUResearchModel}[kind].load(path)
        else:
            model = ResearchModel.load(path)
        context = model.training_context_
        training = model.training_result_
        assert training.status == "succeeded"
        rows = result.predictions[["date", "symbol"]].merge(frame, on=["date", "symbol"], validate="one_to_one")
        inputs = runner._model_input(SimpleNamespace(_wfo_spec=runner.model_specs[0]), rows, "test")
        restored = model.predict(inputs)
        np.testing.assert_allclose(restored, result.predictions.score, rtol=1e-5, atol=1e-7)
        now = datetime.now(timezone.utc).isoformat()
        provenance = PredictionProvenance(
            model_id=json_hash({"spec": context["model_identity"], "artifact": file_hash(path)}),
            implementation_id=context["model_identity"], artifact_id=file_hash(path),
            training_data_id=context["dataset_identity"], feature_id=json_hash(context["feature_identity"]),
            prediction_data_id=frame_hash(rows), training_cutoff=str(pd.Timestamp(context["selection_label_exit"]).date()),
            training_completed_at=training.training_completed_at, artifact_available_at=now,
            max_label_exit=str(pd.Timestamp(context["max_label_exit"]).date()), role="test",
            score_semantics="ranking_score_not_expected_return", qualification=REUSE,
            experiment_id="joint-contract", window_id="fold-0",
            preprocessor_id=(json_hash(context["preprocessing_state"]) if kind in {"mlp", "gru"}
                             else file_hash(path)),
            input_geometry_id=json_hash(context["input_geometry"]), selection_used=context["selection_used"],
            selection_label_exit=str(pd.Timestamp(context["selection_label_exit"]).date()))
        mapping = {(0, role): replace(provenance, role=role)
                   for role in ("train", "validation", "test")}
        stage_receipts = result.prediction_receipts(mapping)
        # Stored WFO scores have no recorded generation clock; re-inference does.
        assert all(receipt.predictions.generated_at.isna().all() for receipt in stage_receipts)
        scores = rows[["date", "symbol"]].assign(score=restored.to_numpy())
        receipt = receipt_from_scores(provenance, scores, generated_at=now, available_at=now,
            replay_available_at=pd.to_datetime(scores.date).dt.tz_localize("UTC") + pd.Timedelta(hours=16),
            source_ids=(file_hash(path),))
        assert pd.Timestamp(training.training_completed_at) <= pd.Timestamp(now)
        if kind in {"mlp", "gru"}:
            assert provenance.preprocessor_id == json_hash(model.fitted_preprocessing_state)
        else:
            # Legacy fitted tabular transforms live inside the checkpoint, not
            # in TrainingRequest's empty external preprocessing declaration.
            assert provenance.preprocessor_id == provenance.artifact_id
        assert provenance.feature_id == json_hash([asdict(ref) for ref in runner.model_specs[0].features])
        assert pd.Timestamp(provenance.max_label_exit) <= pd.Timestamp(provenance.training_cutoff)
        assert pd.Timestamp(provenance.selection_label_exit) <= pd.Timestamp(provenance.training_cutoff)
        outputs[kind] = receipt
    return outputs


@pytest.mark.parametrize("method", ["score", "zscore", "rank"])
def test_restored_training_and_neural_models_fuse(trained_predictions, method):
    members = tuple(EnsembleMember(kind, .2) for kind in trained_predictions)
    definition = EnsembleDefinition("joint", "1", members, method, 5, 1.0, 2)
    universe = next(iter(trained_predictions.values())).predictions[["date", "symbol"]]
    result = fuse_predictions(definition, trained_predictions, universe=universe,
        experiment_id="joint-contract", window_id="fold-0")
    assert result.predictions.status.eq("AVAILABLE").all()
    assert result.contributions.effective_weight.eq(.2).all()
    assert set(result.contributions.receipt_id) == {r.receipt_id for r in trained_predictions.values()}


def test_training_clocks_and_selection_maturity_govern_rolling(trained_predictions):
    for receipt in trained_predictions.values():
        universe = receipt.predictions[["date", "symbol"]]
        decisions = universe[["date"]].drop_duplicates().assign(
            decision_at=lambda f: pd.to_datetime(f.date).dt.tz_localize("UTC") + pd.Timedelta(hours=17))
        live = assemble_rolling([receipt], definition=RollingDefinition(),
            decisions=decisions, expected_universe=universe)
        assert not live.candidates.eligible.any()
        replay = assemble_rolling([receipt], definition=RollingDefinition(mode="historical_replay"),
            decisions=decisions, expected_universe=universe)
        assert replay.candidates.selected.all()
        np.testing.assert_allclose(replay.predictions.score, receipt.predictions.score)
        with pytest.raises(ValueError, match="training completion"):
            receipt_from_scores(receipt.provenance, receipt.predictions,
                generated_at="2020-03-01T16:00:00Z")
        immature = replace(receipt.provenance, selection_label_exit="2021-01-01")
        excluded = assemble_rolling([receipt_from_scores(immature, receipt.predictions,
            replay_available_at=receipt.predictions.replay_available_at)],
            definition=RollingDefinition(mode="historical_replay"), decisions=decisions,
            expected_universe=universe)
        assert not excluded.candidates.eligible.any()


@pytest.mark.parametrize("kind", ["mlp", "gru"])
def test_neural_dense_partitioned_joint_contract(bundle, kind):
    pytest.importorskip("torch")
    builder, dates, dataset = bundle
    parameters = dict(max_epochs=1, batch_size=64, dropout=0.0, device="cpu")
    if kind == "mlp":
        parameters.update(hidden_layers=(4,))
    else:
        parameters.update(hidden_size=4, sequence_length=4)
    spec = ModelSpec(kind, "neural-v1", parameters,
        tuple(FeatureRef.legacy(name) for name in builder.factor_names), 7, 1, "research_v2")
    runner = WalkForwardRunner(_runner(kind).splitter, model_name=kind,
        model_specs=[spec], feature_names=builder.factor_names, top_k=2, minimum_cross_section=4)
    dense = runner.run(dataset.to_frame(), calendar=dates, history_source=dataset)
    partitioned = runner.run_partitioned(dataset, calendar=dates)
    assert_results_equal(dense, partitioned)
