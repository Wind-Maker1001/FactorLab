"""Verified model-report comparison and historical Test inference."""

from dataclasses import asdict
import hashlib
import io
import json
from pathlib import Path
from typing import Any, Dict, List, Optional
import pandas as pd
import factorlab.config as config_api
import factorlab.data as data_api
import factorlab.data.download_status as data_download_status_api
import factorlab.data.provenance as data_provenance_api
import factorlab.dataset.identity as dataset_identity_api
import factorlab.errors as errors_api
import factorlab.metrics as metrics_api
import factorlab.reports as reports_api
import factorlab.reproducibility as reproducibility_api
import factorlab.validation.walk_forward as validation_walk_forward_api
from factorlab.application import artifacts as artifact_service, dataset_workflow, market_inputs
import logging

LOGGER = logging.getLogger("factorlab")


def _latest_model_output(config: config_api.ResearchConfig, model_name: str) -> Path:
    root = config.paths.model_results_dir / model_name
    required = (
        "predictions.parquet",
        "prediction_summary.csv",
        "portfolio_metrics.csv",
        "execution_nav.csv",
        "execution_portfolio_metrics.csv",
        "execution_rejections.csv",
        "walk_forward_results.csv",
        "summary.md",
    )
    candidates = []
    if root.exists():
        for path in root.iterdir():
            if not path.is_dir() or not all(
                (path / name).is_file() for name in required
            ):
                continue
            manifest_path = config.paths.runs_dir / path.name / "manifest.json"
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, ValueError, AttributeError):
                continue
            if manifest.get("status") != "success":
                continue
            if manifest.get("run_id") != path.name:
                continue
            if manifest.get("command") != "walk-forward":
                continue
            if manifest.get("model") != model_name:
                continue
            candidates.append(path)
    if not candidates:
        raise errors_api.FactorLabError(
            "No completed %s report; run walk-forward --model %s first"
            % (model_name, model_name)
        )
    return sorted(candidates, key=lambda path: path.name)[-1]


def _comparison_provenance(
    payload: Dict[str, Any], description: str
) -> Dict[str, Any]:
    try:
        return reproducibility_api.validate_provenance(payload)
    except ValueError as exc:
        raise errors_api.FactorLabError(
            "%s has missing or unknown provenance: %s" % (description, exc)
        ) from exc


def _prediction_oos_keys(
    model_name: str,
    output_dir: Path,
    manifest: Dict[str, Any],
    target_col: str,
    *,
    content: Optional[bytes] = None,
) -> pd.DataFrame:
    prediction_path = output_dir / "predictions.parquet"
    expected_sha256 = manifest.get("predictions_sha256")
    if (
        not isinstance(expected_sha256, str)
        or len(expected_sha256) != 64
        or any(character not in "0123456789abcdefABCDEF" for character in expected_sha256)
    ):
        raise errors_api.FactorLabError(
            "%s run has missing or unknown predictions_sha256 provenance"
            % model_name
        )
    if content is None:
        try:
            content = prediction_path.read_bytes()
        except OSError as exc:
            raise errors_api.FactorLabError("%s predictions.parquet is unreadable" % model_name) from exc
    actual_sha256 = hashlib.sha256(content).hexdigest()
    if expected_sha256.lower() != actual_sha256:
        raise errors_api.FactorLabError(
            "%s predictions.parquet SHA-256 mismatch" % model_name
        )
    try:
        predictions = pd.read_parquet(io.BytesIO(content))
    except Exception as exc:
        raise errors_api.FactorLabError(
            "%s predictions.parquet is unreadable" % model_name
        ) from exc
    key_columns = ["date", "symbol", "fold"]
    audit_columns = ["entry_date", "exit_date", target_col]
    comparison_columns = key_columns + audit_columns
    missing = [name for name in comparison_columns if name not in predictions]
    if missing:
        raise errors_api.FactorLabError(
            "%s predictions are missing OOS identity/audit columns: %s"
            % (model_name, ", ".join(missing))
        )
    keys = predictions.loc[:, comparison_columns].copy()
    required_non_null = key_columns + ["entry_date", "exit_date"]
    if keys.empty or keys[required_non_null].isna().any().any():
        raise errors_api.FactorLabError(
            "%s predictions contain empty or null OOS keys" % model_name
        )
    if keys["symbol"].map(lambda value: not str(value).strip()).any():
        raise errors_api.FactorLabError("%s predictions contain blank symbols" % model_name)
    try:
        keys["date"] = pd.to_datetime(keys["date"], errors="raise").dt.normalize()
        keys["entry_date"] = pd.to_datetime(
            keys["entry_date"], errors="raise"
        ).dt.normalize()
        keys["exit_date"] = pd.to_datetime(
            keys["exit_date"], errors="raise"
        ).dt.normalize()
        keys[target_col] = pd.to_numeric(keys[target_col], errors="raise")
        keys.sort_values(key_columns, kind="mergesort", inplace=True)
    except (TypeError, ValueError) as exc:
        raise errors_api.FactorLabError(
            "%s predictions contain invalid OOS keys" % model_name
        ) from exc
    if keys.duplicated(key_columns).any():
        raise errors_api.FactorLabError(
            "%s predictions contain duplicate (date, symbol, fold) OOS keys"
            % model_name
        )
    invalid_windows = ~(
        (keys["date"] < keys["entry_date"])
        & (keys["entry_date"] < keys["exit_date"])
    )
    if invalid_windows.any():
        raise errors_api.FactorLabError(
            "%s predictions contain invalid label audit windows" % model_name
        )
    return keys.reset_index(drop=True)


def _verify_model_artifacts(
    model_name: str,
    output_dir: Path,
    manifest: Dict[str, Any],
) -> Dict[str, bytes]:
    """Validate artifacts and pin report bytes for the comparison consumers.

    Large model binaries are hashed as streams, not retained in memory.
    CSV/Parquet reports are parsed from the exact verified byte snapshots.
    """

    expected = manifest.get("model_artifact_sha256")
    if not isinstance(expected, dict) or not expected:
        raise errors_api.FactorLabError(
            "%s run has missing model artifact hash inventory" % model_name
        )
    required = {
        "predictions.parquet",
        "prediction_summary.csv",
        "portfolio_metrics.csv",
        "execution_nav.csv",
        "execution_portfolio_metrics.csv",
        "execution_rejections.csv",
        "walk_forward_results.csv",
        "summary.md",
    }
    if "stage_diagnostics_version" in manifest:
        version = manifest["stage_diagnostics_version"]
        evidence = manifest.get("stage_diagnostic_provenance")
        if (type(version) is not int or version != 1 or not isinstance(evidence, dict)
                or evidence.get("policy") != artifact_service._stage_diagnostic_policy()):
            raise errors_api.FactorLabError("%s has unknown stage diagnostic policy/version" % model_name)
        required |= artifact_service._STAGE_ARTIFACTS | {"walk_forward_results.parquet"}
    elif artifact_service._STAGE_ARTIFACTS.intersection(expected):
        raise errors_api.FactorLabError("%s stage diagnostic artifacts lack producer provenance" % model_name)
    calendar_artifacts = {"evaluation_calendar.csv", "evaluation_calendar.parquet"}
    if "inference_input_version" in manifest:
        version = manifest["inference_input_version"]
        if type(version) is not int or version != 1 or not artifact_service._is_sha256(manifest.get("inference_calendar_sha256")):
            raise errors_api.FactorLabError("%s has unknown inference calendar policy/version" % model_name)
        required |= calendar_artifacts
    elif calendar_artifacts.intersection(expected) or "inference_calendar_sha256" in manifest:
        raise errors_api.FactorLabError("%s inference calendar artifacts lack producer provenance" % model_name)
    if not required.issubset(expected):
        missing = sorted(required.difference(expected))
        raise errors_api.FactorLabError(
            "%s artifact hash inventory is missing: %s"
            % (model_name, ", ".join(missing))
        )
    actual = {}
    snapshots = {}
    for path in sorted(output_dir.rglob("*")):
        if not path.is_file():
            continue
        if path.is_symlink() or output_dir.resolve() not in path.resolve().parents:
            raise errors_api.FactorLabError("%s model artifact path escapes its root" % model_name)
        name = path.relative_to(output_dir).as_posix()
        # Train cohorts expand and overlap. The human-readable raw CSV can
        # be very large and is never parsed by comparison; hash it as a
        # stream. Its lossless Parquet is pinned only until stage validation.
        if path.suffix in {".csv", ".parquet"} and name != "stage_predictions.csv":
            content = path.read_bytes()
            snapshots[name] = content
            actual[name] = hashlib.sha256(content).hexdigest()
        else:
            actual[name] = dataset_identity_api.file_hash(path)
    if set(actual) != set(expected):
        raise errors_api.FactorLabError(
            "%s model artifact inventory differs from its manifest" % model_name
        )
    modified = [
        name
        for name in sorted(actual)
        if not artifact_service._is_sha256(expected.get(name))
        or actual[name].lower() != str(expected[name]).lower()
    ]
    if modified:
        raise errors_api.FactorLabError(
            "%s model artifact SHA-256 mismatch (%s)"
            % (model_name, ", ".join(modified))
        )
    return snapshots


def _verified_inference_calendar(
    model_name: str, manifest: Dict[str, Any], artifacts: Dict[str, bytes],
) -> Optional[pd.DatetimeIndex]:
    """Use only pinned report bytes. Never infer sessions or reopen market caches."""
    if "inference_input_version" not in manifest:
        return None
    try:
        if type(manifest["inference_input_version"]) is not int or manifest["inference_input_version"] != 1:
            raise ValueError("unknown version")
        table = pd.read_parquet(io.BytesIO(artifacts["evaluation_calendar.parquet"]))
        if list(table.columns) != ["date"] or table.empty:
            raise ValueError("calendar must contain exactly the date column")
        if not pd.api.types.is_datetime64_ns_dtype(table["date"].dtype):
            raise ValueError("calendar dates must be datetime64[ns]")
        dates = pd.DatetimeIndex(table["date"])
        if (dates.hasnans or dates.tz is not None or dates.has_duplicates
                or not dates.is_monotonic_increasing or not dates.equals(dates.normalize())):
            raise ValueError("calendar must contain unique increasing tz-naive trading dates")
        data_config = manifest.get("config", {}).get("data", {})
        if (dates.min() < pd.Timestamp(data_config["start"])
                or dates.max() > pd.Timestamp(data_config["end"])):
            raise ValueError("calendar lies outside the producer research window")
        if validation_walk_forward_api.diagnostic_frame_sha256(table) != manifest.get("inference_calendar_sha256"):
            raise ValueError("calendar semantic SHA-256 differs from producer evidence")
        stored = pd.read_csv(io.BytesIO(artifacts["evaluation_calendar.csv"]), dtype=str, keep_default_na=False)
        canonical = pd.read_csv(io.BytesIO(table.to_csv(index=False).encode("utf-8")), dtype=str, keep_default_na=False)
        pd.testing.assert_frame_equal(stored, canonical, check_exact=True)
        return dates
    except Exception as exc:
        raise errors_api.FactorLabError("%s inference calendar evidence is invalid: %s" % (model_name, exc)) from exc


def _inference_options(config: config_api.ResearchConfig) -> metrics_api.RobustnessOptions:
    return metrics_api.RobustnessOptions(
        **{key: value for key, value in asdict(config.inference).items() if key != "enabled"},
        holding_days=config.label.holding_days, random_seed=config.seed,
    )


def _verified_inference_daily(
    config: config_api.ResearchConfig, model_name: str, artifacts: Dict[str, bytes],
) -> pd.DataFrame:
    """Recompute metrics from fixed Test scores; do not refit/rescore/select."""
    try:
        predictions = pd.read_parquet(io.BytesIO(artifacts["predictions.parquet"]))
        evaluation = metrics_api.evaluate_predictions(
            predictions, target_col=dataset_workflow._target_column(config),
            top_k=config.portfolio.top_k, minimum_cross_section=config.evaluation.min_cross_section,
            regime_col="MARKET_REGIME" if config.market_regime.enabled else None,
        )
        stages = pd.read_parquet(io.BytesIO(artifacts["stage_prediction_daily.parquet"]))
        stages = stages.loc[stages["stage"].eq("HISTORICAL_TEST")]
        columns = list(evaluation.daily.columns)
        actual = stages[columns].sort_values(["fold", "date"]).reset_index(drop=True)
        expected = evaluation.daily.sort_values(["fold", "date"]).reset_index(drop=True)
        pd.testing.assert_frame_equal(
            actual.astype(object).where(actual.notna(), None),
            expected.astype(object).where(expected.notna(), None), check_dtype=False, check_exact=True,
        )
        daily = evaluation.daily.copy()
        if not config.market_regime.enabled:
            daily = daily.drop(columns="regime")
        daily["model_name"] = model_name
        daily["stage"] = "HISTORICAL_TEST"
        return daily
    except Exception as exc:
        raise errors_api.FactorLabError("%s inference Test metrics differ from verified scores: %s" % (model_name, exc)) from exc


def _verified_stage_cohort(
    model_name: str,
    output_dir: Path,
    manifest: Dict[str, Any],
    artifacts: Dict[str, bytes],
) -> Optional[pd.DataFrame]:
    """Validate stage diagnostics from already-verified bytes, not paths."""
    if "stage_diagnostics_version" not in manifest:
        return None
    try:
        tables = {
            name: pd.read_parquet(io.BytesIO(artifacts[name + ".parquet"]))
            for name in artifact_service._STAGE_TABLE_ATTRIBUTES
        }
        result = validation_walk_forward_api.WalkForwardResult(
            predictions=pd.read_parquet(io.BytesIO(artifacts["predictions.parquet"])),
            fold_summary=pd.read_parquet(io.BytesIO(artifacts["walk_forward_results.parquet"])),
            validation_metrics=pd.DataFrame(), coefficients=pd.DataFrame(), model_paths=(),
            **{attribute: tables[name] for name, attribute in artifact_service._STAGE_TABLE_ATTRIBUTES.items()},
        )
        binding = artifact_service._stage_manifest_binding(
            result, output_dir, manifest["model_artifact_sha256"],
            manifest.get("dataset_sha256"), manifest.get("universe_version"),
        )
        if binding != manifest.get("stage_diagnostic_provenance"):
            raise errors_api.FactorLabError("%s stage diagnostics differ from producer provenance" % model_name)
        # These small CSVs are the human-readable views of the canonical
        # Parquets, not independent sources of metrics. Check their cells
        # even if somebody reseals the byte inventory after changing a CSV.
        # Raw expanding-Train CSV is streamed only and never parsed here.
        for name, table in tables.items():
            if name == "stage_predictions":
                continue
            stored_csv = pd.read_csv(
                io.BytesIO(artifacts[name + ".csv"]),
                dtype=str, keep_default_na=False,
            )
            canonical_csv = pd.read_csv(
                io.BytesIO(table.to_csv(index=False).encode("utf-8")),
                dtype=str, keep_default_na=False,
            )
            try:
                pd.testing.assert_frame_equal(stored_csv, canonical_csv, check_exact=True)
            except AssertionError as exc:
                raise errors_api.FactorLabError(
                    "%s stage diagnostic CSV/Parquet values differ (%s)" % (model_name, name)
                ) from exc
        audit = tables["stage_prediction_audit"]
        if not audit["model_name"].eq(model_name).all():
            raise errors_api.FactorLabError("Stage diagnostic model identity differs from its report")
        config = manifest.get("config", {})
        factors = config.get("factors")
        target = "EXCESS_RET%d" % config.get("label", {}).get("holding_days", 5)
        expected = {
            "random_seed": config.get("seed"),
            "top_k": config.get("portfolio", {}).get("top_k"),
            "minimum_cross_section": config.get("evaluation", {}).get("min_cross_section"),
            "target_column": target,
            # CLI does not offer a mutable selection metric. The fixed
            # default is part of its experiment protocol, not Test feedback.
            "selection_metric": "prediction_rank_ic_mean",
        }
        if any(value is None or not audit[name].eq(value).all() for name, value in expected.items()):
            raise errors_api.FactorLabError("Stage diagnostic protocol differs from producer config")
        if any(json.loads(value) != factors for value in audit["feature_names"]):
            raise errors_api.FactorLabError("Stage diagnostic features differ from producer config")
        # Scores and selected parameters legitimately differ by model; only
        # actual cohort/feature/label/fit-input identities must match.
        columns = [
            "fold", "stage", "source_keys_sha256", "source_sha256",
            "fit_source_keys_sha256", "fit_source_sha256",
            "signal_start", "signal_end", "label_min_entry", "label_max_entry",
            "label_min_exit", "label_max_exit", "maturity_boundary", "rows", "labeled_rows",
        ]
        return audit[columns].sort_values(["fold", "stage"], kind="mergesort").reset_index(drop=True)
    except errors_api.FactorLabError:
        raise
    except Exception as exc:
        raise errors_api.FactorLabError("%s stage diagnostic evidence is invalid: %s" % (model_name, exc)) from exc


def _comparison_record(model_name: str, output_dir: Path, *, artifacts: Optional[Dict[str, bytes]] = None) -> Dict[str, Any]:
    def read_csv(filename):
        return pd.read_csv(output_dir / filename if artifacts is None else io.BytesIO(artifacts[filename]))

    prediction = read_csv("prediction_summary.csv")
    overall = prediction.loc[
        prediction["scope"].astype(str).str.upper() == "OVERALL"
    ]
    if len(overall) != 1:
        raise errors_api.FactorLabError("%s report has no unique OVERALL row" % model_name)
    metrics = read_csv("portfolio_metrics.csv")
    if not {"metric", "value"}.issubset(metrics.columns):
        raise errors_api.FactorLabError("%s portfolio metrics are malformed" % model_name)
    record: Dict[str, Any] = {
        "model_name": model_name,
        "run_id": output_dir.name,
        "stage_diagnostics_available": (
            "stage_prediction_summary.parquet" in artifacts if artifacts is not None
            else (output_dir / "stage_prediction_summary.parquet").is_file()
        ),
    }
    record.update(
        {
            name: value
            for name, value in overall.iloc[0].items()
            if name not in {"scope", "period"}
        }
    )
    record.update(dict(zip(metrics["metric"], metrics["value"])))
    execution_metrics_path = output_dir / "execution_portfolio_metrics.csv"
    if (artifacts is None and not execution_metrics_path.is_file()) or (artifacts is not None and "execution_portfolio_metrics.csv" not in artifacts):
        raise errors_api.FactorLabError(
            "%s execution portfolio metrics are missing" % model_name
        )
    execution_metrics = read_csv("execution_portfolio_metrics.csv")
    if not {"metric", "value"}.issubset(execution_metrics.columns):
        raise errors_api.FactorLabError(
            "%s execution portfolio metrics are malformed" % model_name
        )
    record.update(
        {
            "execution_%s" % metric: value
            for metric, value in zip(
                execution_metrics["metric"], execution_metrics["value"]
            )
        }
    )
    return record


def _combine_model_tables(
    outputs: Dict[str, Path],
    filename: str,
    *,
    required: bool,
    artifact_snapshots: Optional[Dict[str, Dict[str, bytes]]] = None,
) -> pd.DataFrame:
    parts: List[pd.DataFrame] = []
    for model_name, output_dir in outputs.items():
        path = output_dir / filename
        snapshot = None if artifact_snapshots is None else artifact_snapshots[model_name]
        if (snapshot is None and not path.is_file()) or (snapshot is not None and filename not in snapshot):
            if required:
                raise errors_api.FactorLabError(
                    "%s report is missing %s" % (model_name, filename)
                )
            continue
        try:
            reader = pd.read_parquet if path.suffix == ".parquet" else pd.read_csv
            table = reader(path if snapshot is None else io.BytesIO(snapshot[filename]))
        except Exception as exc:
            raise errors_api.FactorLabError(
                "%s report has unreadable %s" % (model_name, filename)
            ) from exc
        if filename == "stage_prediction_audit.parquet":
            # Fixed-weight/tree models have an entirely missing alpha;
            # Ridge has floats. Give this optional numeric field the same
            # explicit type before concat, rather than relying on pandas'
            # deprecated all-NA inference. Never drop the audit column.
            table["selected_alpha"] = pd.to_numeric(
                table["selected_alpha"], errors="raise",
            ).astype("float64")
        table.insert(0, "source_run_id", output_dir.name)
        if "model_name" not in table:
            table.insert(1, "model_name", model_name)
        parts.append(table)
    if not parts:
        return pd.DataFrame(columns=["source_run_id", "model_name"])
    return pd.concat(parts, ignore_index=True, sort=False)


def _shared_model_security_provenance(
    manifests: Dict[str, Dict[str, Any]]
) -> Dict[str, Any]:
    """Return one exact security-data identity shared by all model runs."""

    sha_fields = (
        "security_data_version",
        "security_data_manifest_sha256",
        "security_status_sha256",
        "listing_dates_sha256",
    )
    text_fields = (
        "security_data_source",
        "security_data_source_version",
    )
    mapping_fields = (
        "security_data_input_sha256",
        "security_data_input_files",
    )
    result: Dict[str, Any] = {}
    for field in sha_fields:
        values = [payload.get(field) for payload in manifests.values()]
        if not values or any(value != values[0] for value in values):
            raise errors_api.FactorLabError(
                "Model reports use different security-data identity (%s)" % field
            )
        if not artifact_service._is_sha256(values[0]):
            raise errors_api.FactorLabError(
                "Model reports have unknown security-data identity (%s)" % field
            )
        result[field] = values[0]
    for field in text_fields:
        values = [payload.get(field) for payload in manifests.values()]
        if (
            not values
            or any(value != values[0] for value in values)
            or not isinstance(values[0], str)
            or not values[0].strip()
        ):
            raise errors_api.FactorLabError(
                "Model reports use different or unknown security-data source (%s)"
                % field
            )
        result[field] = values[0]
    for field in mapping_fields:
        values = [payload.get(field) for payload in manifests.values()]
        if (
            not values
            or any(value != values[0] for value in values)
            or not isinstance(values[0], dict)
        ):
            raise errors_api.FactorLabError(
                "Model reports use different or unknown security-data inputs (%s)"
                % field
            )
        result[field] = dict(values[0])
    if any(
        not artifact_service._is_sha256(value)
        for value in result["security_data_input_sha256"].values()
    ):
        raise errors_api.FactorLabError("Model reports have invalid security-data input hashes")
    return result


def command_compare_models(config: config_api.ResearchConfig, run: reproducibility_api.RunManifest) -> None:
    """Compare all four pre-registered models without selecting a winner."""

    data_download_status_api.assert_no_unresolved(market_inputs._download_guard_root(config))
    model_names = ("factor_score", "ridge", "lightgbm", "xgboost")
    outputs = {name: _latest_model_output(config, name) for name in model_names}
    manifests = {
        name: json.loads(
            (config.paths.runs_dir / path.name / "manifest.json").read_text(
                encoding="utf-8"
            )
        )
        for name, path in outputs.items()
    }
    current_provenance = _comparison_provenance(
        run.payload, "Current compare-models run"
    )
    for name, payload in manifests.items():
        source_provenance = _comparison_provenance(
            payload, "%s source run" % name
        )
        provenance_mismatches = [
            field
            for field in reproducibility_api.PROVENANCE_FIELDS
            if source_provenance[field] != current_provenance[field]
        ]
        if provenance_mismatches:
            raise errors_api.FactorLabError(
                "%s source run provenance differs from the current environment (%s)"
                % (name, ", ".join(provenance_mismatches))
            )
    current_config = config.to_dict()
    if any(payload.get("config") != current_config for payload in manifests.values()):
        raise errors_api.FactorLabError(
            "Model reports were not produced from the current identical config"
        )
    dataset_versions = {
        payload.get("dataset_sha256") for payload in manifests.values()
    }
    universe_versions = {
        payload.get("universe_version") for payload in manifests.values()
    }
    if (
        len(dataset_versions) != 1
        or not artifact_service._is_sha256(next(iter(dataset_versions), None))
    ):
        raise errors_api.FactorLabError("Model reports use different or unknown dataset versions")
    if (
        len(universe_versions) != 1
        or not artifact_service._is_sha256(next(iter(universe_versions), None))
    ):
        raise errors_api.FactorLabError("Model reports use different or unknown PIT universe versions")
    # Check shared input identities before interpreting the new stage
    # evidence. An unknown dataset must retain its original fail-fast error,
    # even when its report also includes diagnostic tables.
    artifact_snapshots = {}
    stage_cohorts = {}
    inference_calendars = {}
    oos_keys = {}
    for name, payload in manifests.items():
        artifact_snapshots[name] = _verify_model_artifacts(name, outputs[name], payload)
        oos_keys[name] = _prediction_oos_keys(
            name, outputs[name], payload, dataset_workflow._target_column(config),
            content=artifact_snapshots[name]["predictions.parquet"],
        )
        if name != model_names[0] and not oos_keys[model_names[0]].equals(oos_keys[name]):
            raise errors_api.FactorLabError(
                "Model reports do not use identical out-of-sample keys, label "
                "windows, and realised targets"
            )
        stage_cohorts[name] = _verified_stage_cohort(
            name, outputs[name], payload, artifact_snapshots[name],
        )
        inference_calendars[name] = _verified_inference_calendar(name, payload, artifact_snapshots[name])
        # Raw Train/Validation predictions stay in each source report. Do
        # not retain or concatenate millions of expanding-training rows.
        artifact_snapshots[name].pop("stage_predictions.parquet", None)
    stage_available = all(cohort is not None for cohort in stage_cohorts.values())
    if any(cohort is not None for cohort in stage_cohorts.values()) != stage_available:
        raise errors_api.FactorLabError("Cannot mix legacy reports and complete stage diagnostics")
    if stage_available:
        reference_stage = stage_cohorts[model_names[0]]
        if any(not reference_stage.equals(stage_cohorts[name]) for name in model_names[1:]):
            raise errors_api.FactorLabError("Model reports use different stage cohorts or fitted Train inputs")
    inference_calendar = None
    if config.inference.enabled:
        if not stage_available or any(value is None for value in inference_calendars.values()):
            raise errors_api.FactorLabError("Inference requires complete stage diagnostics and verified benchmark calendars; rebuild model reports")
        inference_calendar = inference_calendars[model_names[0]]
        if any(not inference_calendar.equals(inference_calendars[name]) for name in model_names[1:]):
            raise errors_api.FactorLabError("Model reports use different inference benchmark calendars")
    bar_versions = {payload.get("bar_data_version") for payload in manifests.values()}
    if len(bar_versions) != 1 or not artifact_service._is_sha256(next(iter(bar_versions), None)):
        raise errors_api.FactorLabError("Model reports use different or unknown raw bar-data versions")
    for name, payload in manifests.items():
        if data_provenance_api.bar_data_version(payload.get("bar_data_provenance")) != payload["bar_data_version"]:
            raise errors_api.FactorLabError("%s model report has inconsistent bar-data evidence" % name)
    security_provenance = _shared_model_security_provenance(manifests)
    backtest_stock_versions = {
        payload.get("backtest_stock_bars_sha256") for payload in manifests.values()
    }
    backtest_benchmark_versions = {
        payload.get("backtest_benchmark_sha256") for payload in manifests.values()
    }
    if (
        len(backtest_stock_versions) != 1
        or not artifact_service._is_sha256(next(iter(backtest_stock_versions), None))
    ):
        raise errors_api.FactorLabError(
            "Model reports use different or unknown backtest stock-bar inputs"
        )
    if (
        len(backtest_benchmark_versions) != 1
        or not artifact_service._is_sha256(next(iter(backtest_benchmark_versions), None))
    ):
        raise errors_api.FactorLabError(
            "Model reports use different or unknown backtest benchmark inputs"
        )
    execution_bar_versions = {
        payload.get("execution_bars_sha256") for payload in manifests.values()
    }
    if (
        len(execution_bar_versions) != 1
        or not artifact_service._is_sha256(next(iter(execution_bar_versions), None))
    ):
        raise errors_api.FactorLabError(
            "Model reports use different or unknown execution-bar inputs"
        )
    # Historical successful manifests cannot authorize unqualified prices.
    benchmark = market_inputs._load_benchmark_with_warmup(config)
    calendar = data_api.TradingCalendar.from_benchmark_bars(benchmark).dates
    _, admitted_dataset_sha, _ = dataset_workflow._load_verified_dataset(
        config, market_inputs._research_calendar(config, calendar), run,
        full_calendar=calendar, require_execution=True,
    )
    if dataset_versions != {admitted_dataset_sha}:
        raise errors_api.FactorLabError("Model reports differ from the currently admitted dataset")
    comparison = pd.DataFrame(
        [_comparison_record(name, outputs[name], artifacts=artifact_snapshots[name]) for name in model_names]
    )
    comparison_dir = config.paths.report_dir / run.run_id
    combined_folds = _combine_model_tables(
        outputs, "walk_forward_results.csv", required=True,
        artifact_snapshots=artifact_snapshots,
    )
    detail_files = {
        "prediction_summary": ("prediction_summary.csv", True),
        "validation_results": ("validation_results.csv", True),
        "nav": ("nav.csv", True),
        "trades": ("trades.csv", True),
        "positions": ("positions.csv", True),
        "signals": ("signals.csv", True),
        "execution_nav": ("execution_nav.csv", True),
        "execution_trades": ("execution_trades.csv", True),
        "execution_positions": ("execution_positions.csv", True),
        "execution_rejections": ("execution_rejections.csv", True),
        "feature_importance": ("feature_importance.csv", False),
        "ridge_coefficients": ("ridge_coefficients.csv", False),
    }
    if stage_available:
        detail_files.update({
            name: (name + ".parquet", True)
            for name in artifact_service._STAGE_TABLE_ATTRIBUTES if name != "stage_predictions"
        })
    details = {
        "walk_forward_results": combined_folds,
        **{
            output_name: _combine_model_tables(
                outputs, filename, required=required,
                artifact_snapshots=artifact_snapshots,
            )
            for output_name, (filename, required) in detail_files.items()
        },
    }
    robustness = None
    if config.inference.enabled:
        inference_daily = pd.concat([
            _verified_inference_daily(config, name, artifact_snapshots[name]) for name in model_names
        ], ignore_index=True)
        try:
            robustness = metrics_api.evaluate_model_robustness(inference_daily, inference_calendar, _inference_options(config))
        except metrics_api.RobustnessError as exc:
            raise errors_api.FactorLabError("Historical Test inference: %s" % exc) from exc
    summary_path = reports_api.write_model_comparison_report(
        comparison,
        comparison_dir,
        details=details,
        robustness=robustness,
    )
    fold_path = comparison_dir / "walk_forward_results.csv"
    run.payload["market_admission"] = {
        "formal_admission": False, "execution_admission": False,
        "no_live_money": True,
    }
    run.payload["compared_models"] = list(model_names)
    run.payload["source_model_runs"] = {
        name: path.name for name, path in outputs.items()
    }
    run.payload["stage_diagnostics_available"] = stage_available
    run.payload["inference_available"] = robustness is not None
    if robustness is not None:
        run.payload["inference_protocol"] = robustness.protocol
        run.payload["inference_evidence"] = robustness.evidence
        run.payload["inference_calendar_sha256"] = manifests[model_names[0]]["inference_calendar_sha256"]
        run.payload["inference_table_sha256"] = {
            name: validation_walk_forward_api.diagnostic_frame_sha256(table) for name, table in (
                ("inference_daily", robustness.daily), ("model_inference", robustness.summary),
                ("inference_audit", robustness.audit),
            )
        }
        for name in ("inference_daily", "model_inference", "inference_audit"):
            run.add_output(name, comparison_dir / (name + ".parquet"))
    if stage_available:
        run.payload["stage_diagnostics_version"] = 1
        run.payload["stage_diagnostic_policy"] = artifact_service._stage_diagnostic_policy()
        run.payload["source_stage_diagnostic_provenance"] = {
            name: manifests[name]["stage_diagnostic_provenance"] for name in model_names
        }
    run.payload["source_predictions_sha256"] = {
        name: manifests[name]["predictions_sha256"] for name in model_names
    }
    run.payload["source_model_artifact_sha256"] = {
        name: manifests[name]["model_artifact_sha256"] for name in model_names
    }
    run.payload["dataset_sha256"] = next(iter(dataset_versions))
    run.payload["universe_version"] = next(iter(universe_versions))
    run.payload["bar_data_version"] = next(iter(bar_versions))
    run.payload["bar_data_provenance"] = manifests[model_names[0]]["bar_data_provenance"]
    run.payload["source_bar_data_provenance"] = {
        name: payload["bar_data_provenance"] for name, payload in manifests.items()
    }
    run.payload.update(security_provenance)
    run.payload["backtest_stock_bars_sha256"] = next(
        iter(backtest_stock_versions)
    )
    run.payload["backtest_benchmark_sha256"] = next(
        iter(backtest_benchmark_versions)
    )
    run.payload["execution_bars_sha256"] = next(iter(execution_bar_versions))
    run.payload["comparison_artifact_sha256"] = artifact_service._artifact_sha256(comparison_dir)
    run.add_output(
        "model_comparison", comparison_dir / "model_comparison.csv"
    )
    run.add_output("walk_forward_results", fold_path)
    run.add_output("summary", summary_path)
    LOGGER.info(
        "Compared FactorScore, Ridge, LightGBM, and XGBoost without "
        "automatic model selection"
    )
