"""Dataset construction, contract verification, and factor evaluation."""

from datetime import datetime, timezone
import hashlib
import io
import json
from typing import Any, Dict, Optional
import pandas as pd
import factorlab.application.factor_evaluation as application_factor_evaluation_api
import factorlab.config as config_api
import factorlab.data as data_api
import factorlab.data.download_status as data_download_status_api
import factorlab.data.provenance as data_provenance_api
import factorlab.dataset as dataset_api
import factorlab.dataset.identity as dataset_identity_api
import factorlab.errors as errors_api
import factorlab.market as market_api
import factorlab.metrics as metrics_api
import factorlab.reports as reports_api
import factorlab.reproducibility as reproducibility_api
import factorlab.universe.csi500 as universe_csi500_api
import factorlab.universe.filters as universe_filters_api
import factorlab.universe.status as universe_status_api
from factorlab.application import artifacts, market_inputs
import logging

LOGGER = logging.getLogger("factorlab")


def _dataset_contract(config: config_api.ResearchConfig) -> Dict[str, Any]:
    """Return only configuration fields that determine dataset contents."""

    return _dataset_contract_from_snapshot(config.to_dict())


def _dataset_contract_from_snapshot(snapshot: Dict[str, Any]) -> Dict[str, Any]:
    """Extract the dataset-relevant subset from a serialized full config."""

    if not isinstance(snapshot, dict):
        raise errors_api.FactorLabError("serialized config is not a mapping")
    try:
        minimum_cross_section = snapshot["evaluation"]["min_cross_section"]
        factor_list = snapshot["factors"]
        data = snapshot["data"]
        universe = snapshot["universe"]
        label = snapshot["label"]
        preprocessing = snapshot["preprocessing"]
    except (KeyError, TypeError) as exc:
        raise errors_api.FactorLabError(
            "serialized config is missing dataset-contract fields"
        ) from exc
    return {
        "data": data,
        "universe": universe,
        "label": label,
        "preprocessing": preprocessing,
        "market_regime": snapshot.get("market_regime", {"enabled": False}),
        "minimum_cross_section": minimum_cross_section,
        "factor_list": factor_list,
    }


def command_build_dataset(config: config_api.ResearchConfig, run: reproducibility_api.RunManifest) -> None:
    benchmark_snapshot = market_inputs._load_benchmark_snapshot(config)
    benchmark = market_inputs._select_benchmark_with_warmup(config, benchmark_snapshot.frame)
    calendar = data_api.TradingCalendar.from_benchmark_bars(benchmark).dates
    research_calendar = market_inputs._research_calendar(config, calendar)
    membership = market_inputs._load_verified_membership(config, research_calendar)
    universe_version = universe_csi500_api.dataframe_sha256(membership)
    symbols = membership["symbol"].drop_duplicates().sort_values().tolist()
    status, listings, security_manifest = universe_status_api.load_verified_security_data(
        config.paths.universe_dir,
        calendar=calendar,
        membership=membership,
        universe_sha256=universe_version,
        expected_provider=config.universe.status_provider,
    )
    bar_inputs = market_inputs._load_bar_inputs(
        config, membership, benchmark_snapshot
    )
    benchmark, bars, bar_provenance, bar_version = bar_inputs
    admission = market_inputs._admit_bar_inputs(
        config, bar_inputs, membership, calendar, status=status, listings=listings,
    )
    run.payload["market_admission"] = admission
    filter_config = universe_filters_api.UniverseFilterConfig(
        min_listed_days=config.universe.min_listed_days,
        exclude_st=config.universe.exclude_st,
        exclude_suspended=config.universe.exclude_suspended,
        zero_volume_window=config.universe.zero_volume_window_days,
        quality_window=config.universe.data_quality_window_days,
        min_quality_ratio=config.universe.min_valid_ohlcv_ratio,
    )
    options = dataset_api.DatasetBuildOptions(
        factor_names=config.factors,
        holding_days=config.label.holding_days,
        entry_price=config.label.entry_price,
        expected_member_count=config.universe.expected_member_count,
        winsorization=config.preprocessing.winsorization,
        mad_multiplier=config.preprocessing.mad_multiplier,
        minimum_cross_section=config.evaluation.min_cross_section,
        include_market_regime=config.market_regime.enabled,
        filter_config=filter_config,
    )
    builder = dataset_api.DatasetBuilder(options)
    dataset = builder.build(bars, benchmark, membership, status, listings, calendar)
    destination = config.paths.processed_dir / "dataset.parquet"
    builder.write_artifacts(dataset, destination, config.paths.features_dir)
    dataset_manifest_path = config.paths.processed_dir / "dataset_manifest.json"
    dataset_sha256 = dataset_identity_api.file_hash(destination)
    artifacts._atomic_json(
        {
            "schema_version": 4,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "dataset_path": str(destination),
            "dataset_sha256": dataset_sha256,
            "universe_version": universe_version,
            "bar_data_provenance": bar_provenance,
            "bar_data_version": bar_version,
            "security_data_version": security_manifest["security_data_version"],
            "security_data_source": security_manifest["source"],
            "security_data_source_version": security_manifest["source_version"],
            "security_data_manifest_sha256": artifacts._security_manifest_sha256(
                security_manifest
            ),
            "security_status_sha256": security_manifest["status_sha256"],
            "listing_dates_sha256": security_manifest["listings_sha256"],
            "security_data_input_sha256": security_manifest["input_sha256"],
            "factor_list": list(config.factors),
            "target": _target_column(config),
            "rows": int(len(dataset)),
            "dates": int(dataset["date"].nunique()),
            "data_start": config.data.start.isoformat(),
            "data_end": config.data.end.isoformat(),
            "dataset_contract": _dataset_contract(config),
            "market_admission": admission,
            "producer_run_id": run.run_id,
            "producer_provenance": reproducibility_api.validate_provenance(run.payload),
        },
        dataset_manifest_path,
    )
    run.add_output("dataset", destination)
    run.add_output("dataset_manifest", dataset_manifest_path)
    run.payload["dataset_rows"] = int(len(dataset))
    run.payload["dataset_dates"] = int(dataset["date"].nunique())
    run.payload["dataset_sha256"] = dataset_sha256
    run.payload["universe_version"] = universe_version
    run.payload["bar_data_provenance"] = bar_provenance
    run.payload["bar_data_version"] = bar_version
    artifacts._record_security_data_provenance(run, security_manifest)
    LOGGER.info("Dataset written: %d rows across %d dates", len(dataset), dataset["date"].nunique())


def command_evaluate(config: config_api.ResearchConfig, run: reproducibility_api.RunManifest) -> None:
    benchmark = market_inputs._load_benchmark_with_warmup(config)
    full_calendar = data_api.TradingCalendar.from_benchmark_bars(benchmark).dates
    research_calendar = market_inputs._research_calendar(config, full_calendar)
    dataset, dataset_sha256, universe_version = _load_verified_dataset(
        config, research_calendar, run, full_calendar=full_calendar
    )
    application_factor_evaluation_api.evaluate_admitted_dataset(
        config, run, dataset, research_calendar=research_calendar,
        dataset_sha256=dataset_sha256, universe_version=universe_version,
        evaluate=metrics_api.evaluate_factors, write_report=reports_api.write_factor_report,
        target_for_config=_target_column, logger=LOGGER,
    )


def _target_column(config: config_api.ResearchConfig) -> str:
    return "EXCESS_RET%d" % config.label.holding_days


def _load_verified_dataset(
    config: config_api.ResearchConfig,
    research_calendar: pd.DatetimeIndex,
    run: Optional[reproducibility_api.RunManifest] = None,
    *,
    full_calendar: Optional[pd.DatetimeIndex] = None,
    bar_inputs: Optional[tuple] = None,
    require_execution: bool = False,
) -> tuple:
    data_download_status_api.assert_no_unresolved(market_inputs._download_guard_root(config))
    membership = market_inputs._load_verified_membership(config, research_calendar)
    universe_version = universe_csi500_api.dataframe_sha256(membership)
    if bar_inputs is None:
        bar_inputs = market_inputs._load_bar_inputs(config, membership)
    benchmark, _, current_bar_provenance, current_bar_version = bar_inputs
    data_provenance_api.validate_bar_data_provenance(
        current_bar_provenance, benchmark_symbol=config.data.benchmark,
        stock_symbols=membership["symbol"].drop_duplicates().tolist(),
    )
    if current_bar_version != data_provenance_api.bar_data_version(current_bar_provenance):
        raise errors_api.FactorLabError("Pinned bar-data version is inconsistent")
    security_calendar = (
        full_calendar if full_calendar is not None else data_api.TradingCalendar.from_benchmark_bars(benchmark).dates
    )
    if not data_api.TradingCalendar.from_benchmark_bars(benchmark).dates.equals(security_calendar):
        raise errors_api.FactorLabError("Pinned benchmark calendar differs from the dataset consumer calendar")
    security_status, security_listings, security_manifest = universe_status_api.load_verified_security_data(
        config.paths.universe_dir,
        calendar=security_calendar,
        membership=membership,
        universe_sha256=universe_version,
        expected_provider=config.universe.status_provider,
    )
    admission = market_inputs._admit_bar_inputs(
        config, bar_inputs, membership, security_calendar,
        status=security_status, listings=security_listings,
        require_execution=require_execution,
    )
    if run is not None:
        run.payload["market_admission"] = admission
    dataset_path = config.paths.processed_dir / "dataset.parquet"
    manifest_path = config.paths.processed_dir / "dataset_manifest.json"
    if not dataset_path.exists():
        raise errors_api.FactorLabError("Dataset is missing; run build-dataset first")
    if not manifest_path.exists():
        raise errors_api.FactorLabError(
            "Dataset manifest is missing; rebuild the dataset before evaluation"
        )
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, AttributeError) as exc:
        raise errors_api.FactorLabError("Dataset manifest is unreadable") from exc
    # Read the exact bytes that will be parsed.  Hashing the path and opening
    # it again later creates a TOCTOU window when another process atomically
    # replaces dataset.parquet between those two operations.
    try:
        dataset_content = dataset_path.read_bytes()
    except OSError as exc:
        raise errors_api.FactorLabError("Dataset is unreadable") from exc
    dataset_sha256 = hashlib.sha256(dataset_content).hexdigest()
    expected = {
        "schema_version": 4,
        "dataset_sha256": dataset_sha256,
        "universe_version": universe_version,
        "bar_data_version": current_bar_version,
        "security_data_version": security_manifest["security_data_version"],
        "security_data_source": security_manifest["source"],
        "security_data_source_version": security_manifest["source_version"],
        "security_data_manifest_sha256": artifacts._security_manifest_sha256(
            security_manifest
        ),
        "security_status_sha256": security_manifest["status_sha256"],
        "listing_dates_sha256": security_manifest["listings_sha256"],
        "security_data_input_sha256": security_manifest["input_sha256"],
        "factor_list": list(config.factors),
        "target": _target_column(config),
        "data_start": config.data.start.isoformat(),
        "data_end": config.data.end.isoformat(),
        "dataset_contract": _dataset_contract(config),
    }
    mismatches = [name for name, value in expected.items() if manifest.get(name) != value]
    if mismatches:
        raise errors_api.FactorLabError(
            "Dataset manifest mismatch (%s); rebuild before evaluation"
            % ", ".join(mismatches)
        )
    recorded_bar_provenance = data_provenance_api.validate_bar_data_provenance(
        manifest.get("bar_data_provenance"),
        benchmark_symbol=config.data.benchmark,
        stock_symbols=membership["symbol"].drop_duplicates().tolist(),
    )
    if data_provenance_api.bar_data_version(recorded_bar_provenance) != current_bar_version:
        raise errors_api.FactorLabError("Dataset bar-data evidence mismatch; rebuild before evaluation")
    if run is not None:
        run.payload["dataset_producer_run_id"] = manifest.get("producer_run_id")
        run.payload["dataset_producer_provenance"] = manifest.get("producer_provenance")
        run.payload["bar_data_provenance"] = current_bar_provenance
        run.payload["bar_data_version"] = current_bar_version
        artifacts._record_security_data_provenance(run, security_manifest)
    try:
        dataset = pd.read_parquet(io.BytesIO(dataset_content))
    except (OSError, ValueError, TypeError) as exc:
        raise errors_api.FactorLabError("Dataset Parquet content is unreadable") from exc
    required = {
        "date",
        "symbol",
        "entry_date",
        "exit_date",
        _target_column(config),
    }.union(config.factors)
    if config.market_regime.enabled:
        required.update(market_api.MARKET_FEATURE_COLUMNS)
    missing = sorted(required.difference(dataset.columns))
    if missing:
        raise errors_api.FactorLabError(
            "Dataset is missing model/audit columns: %s" % ", ".join(missing)
        )
    if dataset.empty:
        raise errors_api.FactorLabError("Dataset is empty")
    result = dataset.copy()
    result["date"] = pd.to_datetime(result["date"], errors="raise").dt.normalize()
    result.sort_values(["date", "symbol"], kind="mergesort", inplace=True)
    result.reset_index(drop=True, inplace=True)
    if result.duplicated(["date", "symbol"]).any():
        raise errors_api.FactorLabError("Dataset contains duplicate (date, symbol) rows")
    if config.market_regime.enabled:
        if result["MARKET_REGIME"].isna().any():
            raise errors_api.FactorLabError("Dataset contains missing MARKET_REGIME values")
        invalid_regimes = sorted(
            set(result["MARKET_REGIME"].astype(str)).difference(market_api.MARKET_REGIMES)
        )
        if invalid_regimes:
            raise errors_api.FactorLabError(
                "Dataset contains invalid MARKET_REGIME values: %s"
                % ", ".join(invalid_regimes)
            )
        regime_counts = result.groupby("date")["MARKET_REGIME"].nunique()
        if not regime_counts.eq(1).all():
            raise errors_api.FactorLabError(
                "MARKET_REGIME must have exactly one value per trading date"
            )
    if manifest.get("rows") != len(result) or manifest.get("dates") != result["date"].nunique():
        raise errors_api.FactorLabError("Dataset manifest row/date counts do not match the data")
    return result, dataset_sha256, universe_version
