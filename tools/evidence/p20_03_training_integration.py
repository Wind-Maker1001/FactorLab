"""Inference-only joint receipt validation against frozen P20-02 CPU artifacts."""
from __future__ import annotations

import argparse
from dataclasses import replace
import json
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools/validation"))

import numpy as np
import pandas as pd

from p20_01_real_study import eligible_symbols
from factorlab.data.research_input import ResearchInputAdapter
from factorlab.dataset.identity import file_hash, frame_hash, json_hash
from factorlab.dataset.sampling import HistorySampler
from factorlab.factors.standard import compute
from factorlab.models.ensemble import EnsembleDefinition, EnsembleMember, fuse_predictions
from factorlab.models.factory import DEFAULT_CATALOG, FeatureRef, ModelSpec
from factorlab.models.neural import MLPResearchModel, GRUResearchModel
from factorlab.models.receipts import PredictionProvenance, REUSE, receipt_from_scores
from factorlab.models.rolling import RollingDefinition, assemble_rolling
from factorlab.validation.walk_forward import WalkForwardResult


def reconstruct_inputs(study, candidate, source):
    protocol_path = ROOT / "configs/research/p20_02_neural.json"
    protocol = json.loads(protocol_path.read_text())
    original = json.loads((study / "study.json").read_text())
    # Checkout CRLF differs from the source study's LF bytes. Preserve its
    # original feature-definition digest and require the same protocol values.
    assert original["protocol"] == protocol
    adapter = ResearchInputAdapter(candidate, source, file_hash(candidate / "manifest.json"))
    symbols = eligible_symbols(adapter, "2015-01-05", "2018-12-28")
    bars = adapter.bars.loc[adapter.bars.symbol.isin(symbols)].copy()
    bars["date"] = pd.to_datetime(bars.date)
    bars = bars.sort_values(["symbol", "date"]).reset_index(drop=True)
    panel = bars.rename(columns={f"raw_{name}": name for name in ("open", "high", "low", "close")})
    names = protocol["features"]
    dataset = pd.concat([bars[["date", "symbol"]], compute(panel, names, preset=protocol["feature_library"])], axis=1)
    grouped = bars.groupby("symbol", sort=False)
    dataset["entry_date"] = grouped.date.shift(-1)
    dataset["exit_date"] = grouped.date.shift(-6)
    dataset["RAW_RET5"] = grouped.raw_open.shift(-6) / grouped.raw_open.shift(-1) - 1
    dataset = dataset.replace([np.inf, -np.inf], np.nan).sort_values(["date", "symbol"]).reset_index(drop=True)
    assert frame_hash(dataset) == original["dataset_hash"]
    calendar = pd.DatetimeIndex(sorted(bars.date.unique()))
    return protocol, original, dataset, calendar


def run(study, candidate, source, output):
    output.mkdir(parents=True, exist_ok=False)
    protocol, original, dataset, calendar = reconstruct_inputs(study, candidate, source)
    names = protocol['features']
    indexed = dataset.set_index(["date", "symbol"])
    evidence = json.loads((ROOT / "docs/validation/p20-02/evidence.json").read_text())["cpu"]
    assert original["dataset_hash"] == evidence["dataset_hash"]
    assert original["protocol_hash"] == evidence["protocol_hash"]
    receipts, checks = {}, {}
    for kind, cls in (("mlp", MLPResearchModel), ("gru", GRUResearchModel)):
        job = f"{kind}-seed7-cpu"
        root = study / job
        artifact = root / "models" / f"fold_000_{kind}.pkl"
        digest = file_hash(artifact)
        recorded, = [row for row in evidence["checkpoint_replay"] if row["job"] == job and row["fold"] == 0]
        assert digest == recorded["artifact_identity"]
        with zipfile.ZipFile(artifact) as archive:
            manifest = json.loads(archive.read("manifest.json"))
        model = cls.load(artifact)
        context, training = model.training_context_, model.training_result_
        frozen = pd.read_parquet(root / "predictions.parquet").query("fold == 0").copy()
        # Three frozen Test sessions suffice for the integration, not a new study.
        frozen = frozen.loc[frozen.date.isin(sorted(frozen.date.unique())[:3])].reset_index(drop=True)
        keys = pd.MultiIndex.from_frame(frozen[["date", "symbol"]])
        if kind == "gru":
            spec = ModelSpec("gru", "neural-v1", protocol["gru"],
                tuple(FeatureRef.legacy(name) for name in names), 7, 1, "research_v2")
            requirement = DEFAULT_CATALOG.resolve("gru", "neural-v1").requirements(spec)
            values = HistorySampler(dataset, calendar=calendar, requirement=requirement).sample(keys, role="inference")
        else:
            values = indexed.loc[keys, names]
        scores = model.predict(values).to_numpy()
        np.testing.assert_allclose(scores, frozen.score, rtol=1e-5, atol=1e-7)
        now = pd.Timestamp.now(tz="UTC").isoformat()
        summary = pd.read_parquet(root / "folds.parquet").query("fold == 0")
        audit = pd.read_parquet(root / "fit_audit.parquet").query("fold == 0 and stage == 'HISTORICAL_TEST'").iloc[0]
        fold = summary.iloc[0]
        # The replay cutoff is the final consumed label boundary, not the first
        # Test decision cutoff recorded by TrainingRequest.
        cutoff = max(pd.Timestamp(context["max_label_exit"]), pd.Timestamp(context["selection_label_exit"]))
        provenance = PredictionProvenance(
            model_id=context["model_identity"], implementation_id=context["model_identity"],
            artifact_id=digest, training_data_id=audit.fit_source_sha256,
            feature_id=json_hash(context["feature_identity"]), prediction_data_id=frame_hash(indexed.loc[keys, names].reset_index()),
            training_cutoff=str(cutoff.date()), training_completed_at=training.training_completed_at,
            artifact_available_at=now, max_label_exit=str(pd.Timestamp(context["max_label_exit"]).date()),
            role="test", score_semantics="RAW_RET5_ranking_score_not_expected_return", qualification=REUSE,
            experiment_id="p20-03-joint-inference", window_id=json_hash({
                "train": [str(fold.train_start), str(fold.train_end)],
                "validation": [str(fold.validation_start), str(fold.validation_end)], "fold": 0}),
            preprocessor_id=json_hash(manifest["preprocessing"]), input_geometry_id=json_hash({
                "layout": context["input_layout"], "features": names,
                "sequence_length": manifest["config"]["sequence_length"] if kind == "gru" else 1}),
            selection_used=context["selection_used"],
            selection_label_exit=str(pd.Timestamp(context["selection_label_exit"]).date()))
        replay = frozen.date.dt.tz_localize("UTC") + pd.Timedelta(hours=16)
        regenerated = frozen.assign(score=scores)
        walk = WalkForwardResult(regenerated, summary, pd.DataFrame(), pd.DataFrame(), (artifact,))
        receipt, = walk.prediction_receipts({(0, "test"): provenance}, generated_at=now, available_at=now)
        receipt = receipt_from_scores(provenance, receipt.predictions, generated_at=now,
            available_at=now, replay_available_at=replay, source_ids=(digest, file_hash(root / "predictions.parquet")))
        receipt.save(output / f"{kind}_receipt.json")
        receipts[kind] = receipt
        checks[kind] = dict(artifact_id=digest, receipt_id=receipt.receipt_id,
            rows=len(frozen), maximum_score_error=float(np.max(np.abs(scores - frozen.score))),
            provenance=receipt.to_dict()["provenance"], training_request_decision_cutoff=training.decision_cutoff,
            training_result_available_at=training.available_at,
            original_context_dataset_identity=context["dataset_identity"],
            training_data_identity_source="original fit_audit.fit_source_sha256",
            preprocessing_identity_source="original checkpoint manifest.preprocessing")
    universe = receipts["mlp"].predictions[["date", "symbol"]]
    decisions = universe[["date"]].drop_duplicates().assign(
        decision_at=lambda f: f.date.dt.tz_localize("UTC") + pd.Timedelta(hours=17))
    fusion_checks = {}
    for method in ("score", "zscore", "rank"):
        definition = EnsembleDefinition("joint-neural", "1", (
            EnsembleMember("mlp", .5), EnsembleMember("gru", .5)), method, 2, 1.0, 2)
        fused = fuse_predictions(definition, receipts, universe=universe,
            experiment_id="p20-03-joint-inference", window_id="fold-0")
        assert fused.predictions.status.eq("AVAILABLE").all()
        fused.receipt.save(output / f"{method}_receipt.json")
        definition.save(output / f"{method}_definition.json")
        fused.contributions.to_csv(output / f"{method}_contributions.csv", index=False)
        fusion_checks[method] = dict(receipt_id=fused.receipt.receipt_id,
            definition_id=definition.definition_id, available_rows=len(fused.predictions))
    rolling_checks = {}
    for kind, receipt in receipts.items():
        replay = assemble_rolling([receipt], definition=RollingDefinition(mode="historical_replay"),
            decisions=decisions, expected_universe=universe)
        assert replay.candidates.selected.all()
        np.testing.assert_allclose(replay.predictions.score, receipt.predictions.score)
        # Removing the historical flag alone must not make 2026 generation
        # available to a 2017 decision.
        actual = receipt_from_scores(replace(receipt.provenance, qualification="RESEARCH"),
            receipt.predictions, generated_at=receipt.predictions.generated_at,
            available_at=receipt.predictions.available_at)
        live = assemble_rolling([actual], definition=RollingDefinition(),
            decisions=decisions, expected_universe=universe)
        assert not live.candidates.eligible.any()
        replay.candidates.to_csv(output / f"{kind}_replay_candidates.csv", index=False)
        live.candidates.to_csv(output / f"{kind}_live_candidates.csv", index=False)
        rolling_checks[kind] = dict(replay_selected=int(replay.candidates.selected.sum()),
            live_eligible=int(live.candidates.eligible.sum()))
    result = dict(baseline="b249a76a6c76668d95dba2e97aff39834b1dc144", qualification=REUSE,
        source_study_id=file_hash(study / "study.json"), dataset_id=original["dataset_hash"],
        checkpoints=checks, fusion=fusion_checks, rolling=rolling_checks)
    (output / "summary.json").write_text(json.dumps(result, indent=2, allow_nan=False), encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("study", "candidate", "source", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    run(**vars(parser.parse_args()))
