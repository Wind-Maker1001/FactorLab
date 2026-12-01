"""Paper-only forward activation, freezing, signals, and evaluation."""

from dataclasses import replace
from datetime import date, datetime, timezone
import math
from pathlib import Path
from typing import Any, Dict, Optional
from zoneinfo import ZoneInfo
import pandas as pd
import factorlab.config as config_api
import factorlab.data as data_api
import factorlab.data.admission as data_admission_api
import factorlab.data.provenance as data_provenance_api
import factorlab.errors as errors_api
import factorlab.forward as forward_api
import factorlab.forward.integrity as forward_integrity_api
import factorlab.portfolio as portfolio_api
import factorlab.reproducibility as reproducibility_api
import factorlab.universe.csi500 as universe_csi500_api
import factorlab.universe.status as universe_status_api
from factorlab.application import data_ingestion, dataset_workflow, market_inputs
import logging

LOGGER = logging.getLogger("factorlab")


def _forward_runtime_config(
    config: config_api.ResearchConfig, signal_date: date
) -> config_api.ResearchConfig:
    """Pin a daily forward run to exactly its requested information date."""

    if signal_date < config.data.start:
        raise errors_api.FactorLabError("forward signal date is before data.start")
    runtime = replace(config, data=replace(config.data, end=signal_date))
    object.__setattr__(runtime, "config_path", config.config_path)
    object.__setattr__(runtime, "repo_root", config.repo_root)
    runtime.validate()
    return runtime


def _forward_now() -> datetime:
    """Internal clock seam for pre-activation freeze enforcement."""

    return datetime.now(timezone.utc)


def _require_pre_activation_freeze(config: config_api.ResearchConfig) -> None:
    activation = config.forward.activation_date
    if activation is None:
        raise errors_api.FactorLabError("forward.activation_date is required")
    now = _forward_now()
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise errors_api.FactorLabError("internal forward clock must be timezone-aware")
    if now.astimezone(ZoneInfo("Asia/Shanghai")).date() >= activation:
        raise errors_api.FactorLabError(
            "Forward model must be frozen strictly before its activation date"
        )


def _forward_identity(
    config: config_api.ResearchConfig, run: reproducibility_api.RunManifest
) -> tuple:
    if not config.forward.enabled:
        raise errors_api.FactorLabError(
            "Forward Test is disabled; pre-register a future activation in config"
        )
    if config.live_trading:
        raise errors_api.FactorLabError("Forward Test is paper-only; live_trading must be false")
    try:
        provenance = reproducibility_api.validate_provenance(run.payload)
    except ValueError as exc:
        raise errors_api.FactorLabError("Forward run provenance is incomplete: %s" % exc) from exc
    if config.forward.require_clean_worktree and provenance["git_dirty"]:
        raise errors_api.FactorLabError(
            "Forward Test requires a clean committed worktree before publication"
        )
    _assert_current_forward_worktree(config, provenance)
    if config.forward.activation_date is None:
        raise errors_api.FactorLabError("forward.activation_date is required")
    contract = forward_api.forward_contract_sha256(config)
    identifier = forward_api.activation_id(config.forward.activation_date, contract)
    from factorlab._identity import package_root
    context = config.repo_root or Path.cwd()
    if (context / "src/factorlab").resolve() != package_root():
        raise errors_api.FactorLabError("Forward source root does not match the executing FactorLab package")
    source = forward_integrity_api.research_source_sha256(context)
    return provenance, contract, identifier, source


def _assert_current_forward_worktree(
    config: config_api.ResearchConfig, expected_provenance: Dict[str, Any]
) -> None:
    """Recheck code identity immediately before publishing forward evidence."""

    root = config.repo_root or Path.cwd()
    current_commit = reproducibility_api.git_commit(root)
    current_state = reproducibility_api.git_worktree_state(root)
    if current_commit != expected_provenance["git_commit"]:
        raise errors_api.FactorLabError(
            "Git commit changed during the forward run; no evidence was published"
        )
    if current_state.get("git_dirty") is not False:
        raise errors_api.FactorLabError(
            "Git worktree changed during the forward run; no evidence was published"
        )
    if current_state.get("git_diff_sha256") is not None:
        raise errors_api.FactorLabError("Clean forward worktree must not have a diff hash")


def _registered_forward_context(
    config: config_api.ResearchConfig, run: reproducibility_api.RunManifest
) -> tuple:
    provenance, contract, identifier, source = _forward_identity(config, run)
    activation = forward_api.load_forward_activation(
        config.paths.forward_dir,
        identifier,
        expected_contract_sha256=contract,
        expected_source_sha256=source,
    )
    if activation.activation_date != config.forward.activation_date:
        raise errors_api.FactorLabError("Forward activation date differs from current config")
    return provenance, contract, activation, source


def _load_registered_forward_bundle(config, activation, contract, source):
    """Verify the immutable pre-activation model, never fit or rescore here."""

    model_version = config.forward.model_version
    if model_version is None:
        raise errors_api.FactorLabError("forward.model_version is required")
    bundle = forward_api.load_model_bundle(
        config.paths.forward_models_dir / config.forward.model_name / model_version,
        expected_model_name=config.forward.model_name,
        expected_feature_names=config.factors,
        expected_source_sha256=source,
    )
    expected = {
        "model_version": model_version,
        "target": dataset_workflow._target_column(config),
        "training_asof": config.forward.training_asof.isoformat()
        if config.forward.training_asof is not None else None,
        "research_contract_sha256": contract,
        "source_sha256": source,
        "seed": config.seed,
        "parameters": forward_api.selected_forward_model_parameters(config),
    }
    mismatches = [key for key, value in expected.items() if bundle.metadata.get(key) != value]
    if mismatches:
        raise errors_api.FactorLabError(
            "Forward model bundle differs from the registered contract (%s)"
            % ", ".join(mismatches)
        )
    try:
        frozen_at = datetime.strptime(
            bundle.metadata["frozen_at"], "%Y-%m-%dT%H:%M:%S.%fZ"
        ).replace(tzinfo=timezone.utc)
    except (KeyError, TypeError, ValueError) as exc:
        raise errors_api.FactorLabError("Forward model bundle has an invalid frozen_at") from exc
    if frozen_at.astimezone(ZoneInfo(config.forward.timezone)).date() >= activation.activation_date:
        raise errors_api.FactorLabError("Forward model bundle was not frozen before the activation date")
    return bundle


def command_activate_forward(
    config: config_api.ResearchConfig,
    run: reproducibility_api.RunManifest,
    requested_date: date,
) -> None:
    """Create an immutable receipt before a genuine future experiment starts."""

    provenance, contract, identifier, source = _forward_identity(config, run)
    if requested_date != config.forward.activation_date:
        raise errors_api.FactorLabError(
            "--date must exactly match forward.activation_date in the reviewed config"
        )
    _assert_current_forward_worktree(config, provenance)
    receipt = forward_api.register_forward_activation(
        config.paths.forward_dir,
        activation_date=requested_date,
        contract_sha256=contract,
        source_sha256=source,
        git_commit=provenance["git_commit"],
        config_path=config.config_path or "<in-memory-config>",
        timezone_name=config.forward.timezone,
    )
    if receipt.activation_id != identifier:
        raise errors_api.FactorLabError("Forward activation receipt identity is inconsistent")
    run.payload["activation_id"] = receipt.activation_id
    run.payload["activation_manifest_sha256"] = receipt.manifest_sha256
    run.payload["research_contract_sha256"] = contract
    run.payload["source_sha256"] = source
    run.add_output("forward_activation", receipt.path / "manifest.json")
    LOGGER.info(
        "Registered paper-only Forward Test activation %s for %s",
        receipt.activation_id,
        requested_date,
    )


def _load_formal_forward_dataset(config, research_calendar, run, *, full_calendar):
    membership = market_inputs._load_verified_membership(config, research_calendar)
    inputs = market_inputs._load_bar_inputs(config, membership)
    status, listings, _ = universe_status_api.load_verified_security_data(
        config.paths.universe_dir, calendar=full_calendar, membership=membership,
        universe_sha256=universe_csi500_api.dataframe_sha256(membership),
        expected_provider=config.universe.status_provider,
    )
    admission = market_inputs._admit_bar_inputs(config, inputs, membership, full_calendar,
        status=status, listings=listings, require_execution=True)
    dataset = dataset_workflow._load_verified_dataset(config, research_calendar, run,
        full_calendar=full_calendar, bar_inputs=inputs, require_execution=True)
    run.payload["market_admission"] = admission
    return dataset


def command_freeze_forward_model(
    config: config_api.ResearchConfig,
    run: reproducibility_api.RunManifest,
) -> None:
    """Fit one pre-specified model using only labels mature by training_asof."""

    provenance, contract, activation, source = _registered_forward_context(config, run)
    _require_pre_activation_freeze(config)
    training_asof = config.forward.training_asof
    model_version = config.forward.model_version
    if training_asof is None or model_version is None:
        raise errors_api.FactorLabError("Forward model freeze settings are incomplete")
    if config.data.end != training_asof:
        raise errors_api.FactorLabError(
            "freeze-forward-model requires data.end to equal forward.training_asof"
        )

    benchmark = market_inputs._load_benchmark_with_warmup(config)
    full_calendar = data_api.TradingCalendar.from_benchmark_bars(benchmark).dates
    research_calendar = market_inputs._research_calendar(config, full_calendar)
    dataset, dataset_sha256, universe_version = _load_formal_forward_dataset(
        config, research_calendar, run, full_calendar=full_calendar
    )
    parameters = forward_api.selected_forward_model_parameters(config)
    fitted = forward_api.fit_final_model(
        dataset,
        model_name=config.forward.model_name,
        params=parameters,
        feature_names=config.factors,
        target=dataset_workflow._target_column(config),
        training_asof=training_asof,
        seed=config.seed,
    )
    # Fitting can take minutes for tree models.  Recheck time, Git state, and
    # executable source immediately before the immutable directory appears.
    _require_pre_activation_freeze(config)
    _assert_current_forward_worktree(config, provenance)
    if forward_integrity_api.research_source_sha256(config.repo_root or Path.cwd()) != source:
        raise errors_api.FactorLabError(
            "FactorLab source changed during model fitting; no bundle was published"
        )
    bundle = forward_api.save_model_bundle(
        fitted,
        config.paths.forward_models_dir,
        source_dataset_sha256=dataset_sha256,
        source_sha256=source,
        universe_version=universe_version,
        research_contract_sha256=contract,
        git_commit=provenance["git_commit"],
        model_version=model_version,
    )
    run.payload.update(
        {
            "activation_id": activation.activation_id,
            "activation_manifest_sha256": activation.manifest_sha256,
            "research_contract_sha256": contract,
            "source_sha256": source,
            "model": config.forward.model_name,
            "model_version": model_version,
            "model_parameters": parameters,
            "model_bundle_sha256": bundle.metadata["content_sha256"],
            "dataset_sha256": dataset_sha256,
            "universe_version": universe_version,
            "training_rows": bundle.metadata["training_rows"],
            "max_label_exit_date": bundle.metadata["max_label_exit_date"],
            "frozen_at": bundle.metadata["frozen_at"],
        }
    )
    run.add_output("forward_model_bundle", bundle.path)
    LOGGER.info(
        "Frozen %s model %s on %d mature observations",
        bundle.model_name,
        bundle.model_version,
        bundle.metadata["training_rows"],
    )


def _run_forward_child(
    config: config_api.ResearchConfig,
    parent: reproducibility_api.RunManifest,
    command: str,
    operation: Any,
    *,
    require_no_failures: bool = False,
) -> reproducibility_api.RunManifest:
    """Run one existing pipeline stage with its own truthful producer manifest."""

    child = reproducibility_api.RunManifest(
        config,
        command,
        {"parent_run_id": parent.run_id, "forward_refresh": True},
    )
    try:
        operation(config, child)
        if require_no_failures:
            failures = child.payload.get("failures", {})
            nonempty = sorted(
                name
                for name, values in failures.items()
                if values not in (None, {}, [], ())
            )
            if nonempty:
                raise errors_api.FactorLabError(
                    "Forward refresh is incomplete (%s); no signal may be published"
                    % ", ".join(nonempty)
                )
        child.finish("success")
    except Exception as exc:
        try:
            child.finish("failed", "%s: %s" % (type(exc).__name__, exc))
        except Exception:
            LOGGER.exception("Cannot finalise failed %s child manifest", command)
        raise
    parent.payload.setdefault("child_run_ids", {})[command] = child.run_id
    return child


def command_forward_signal(
    config: config_api.ResearchConfig,
    run: reproducibility_api.RunManifest,
    signal_date: date,
    *,
    reissue_reason: Optional[str] = None,
    version: Optional[str] = None,
    generated_at: Optional[datetime] = None,
    refresh_data: bool = True,
) -> None:
    """Serialize the full refresh/build/score/publish transaction."""

    lock_path = config.paths.data_root / ".locks" / "forward-workflow.lock"
    with forward_integrity_api.workflow_lock(lock_path, timeout_seconds=0.0):
        _command_forward_signal_locked(
            config,
            run,
            signal_date,
            reissue_reason=reissue_reason,
            version=version,
            generated_at=generated_at,
            refresh_data=refresh_data,
        )


def _command_forward_signal_locked(
    config: config_api.ResearchConfig,
    run: reproducibility_api.RunManifest,
    signal_date: date,
    *,
    reissue_reason: Optional[str] = None,
    version: Optional[str] = None,
    generated_at: Optional[datetime] = None,
    refresh_data: bool = True,
) -> None:
    """Refresh data, score one close-known cross-section, and append a signal."""

    provenance, contract, activation, source = _registered_forward_context(config, run)
    if config.data.end != signal_date:
        raise errors_api.FactorLabError("Forward runtime data.end must equal --date")
    preflight_timing = forward_api.classify_forward_timing(
        signal_date,
        activation_date=activation.activation_date,
        generated_at=generated_at,
        timezone_name=config.forward.timezone,
        market_close_hour=config.forward.market_close_hour,
        market_close_minute=config.forward.market_close_minute,
        reissue_reason=reissue_reason,
    )

    model_version = config.forward.model_version
    if model_version is None:
        raise errors_api.FactorLabError("forward.model_version is required")
    bundle = _load_registered_forward_bundle(config, activation, contract, source)

    if refresh_data:
        _run_forward_child(
            config,
            run,
            "download-data",
            data_ingestion.command_download,
            require_no_failures=True,
        )
        _run_forward_child(config, run, "build-dataset", dataset_workflow.command_build_dataset)

    benchmark = market_inputs._load_benchmark_with_warmup(config)
    full_calendar = data_api.TradingCalendar.from_benchmark_bars(benchmark).dates
    research_calendar = market_inputs._research_calendar(config, full_calendar)
    normalized_day = pd.Timestamp(signal_date)
    if normalized_day not in research_calendar:
        raise errors_api.FactorLabError("--date is not a CSI500 benchmark trading session")
    if research_calendar.max() != normalized_day:
        raise errors_api.FactorLabError(
            "Benchmark data_asof does not reach exactly the requested signal date"
        )
    dataset, dataset_sha256, universe_version = _load_formal_forward_dataset(
        config, research_calendar, run, full_calendar=full_calendar
    )
    cross_section = dataset.loc[dataset["date"].eq(normalized_day)].copy()
    if cross_section.empty:
        raise errors_api.FactorLabError("Dataset contains no eligible rows on the signal date")
    required_coverage = max(
        config.evaluation.min_cross_section,
        int(
            math.ceil(
                config.universe.expected_member_count
                * config.universe.min_valid_ohlcv_ratio
            )
        ),
    )
    if len(cross_section) < required_coverage:
        raise errors_api.FactorLabError(
            "Signal-day eligible cross-section has only %d rows; at least %d are "
            "required by the PIT/data-quality coverage contract"
            % (len(cross_section), required_coverage)
        )
    finite_features = cross_section.loc[:, list(config.factors)].apply(
        pd.to_numeric, errors="coerce"
    )
    invalid_rows = ~finite_features.apply(lambda column: column.map(math.isfinite)).all(axis=1)
    if invalid_rows.any():
        invalid_symbols = cross_section.loc[invalid_rows, "symbol"].astype(str).tolist()
        raise errors_api.FactorLabError(
            "Signal-day factors are incomplete for %d eligible securities; "
            "no model-side imputation is allowed (%s)"
            % (len(invalid_symbols), ", ".join(invalid_symbols[:10]))
        )
    scores = bundle.predict(finite_features)
    predictions = pd.DataFrame(
        {
            "date": normalized_day,
            "symbol": cross_section["symbol"].to_numpy(),
            "score": scores.to_numpy(dtype=float),
        }
    )
    if not predictions["score"].map(math.isfinite).all():
        raise errors_api.FactorLabError(
            "Signal-day model predictions are non-finite; the complete eligible "
            "cross-section must be recorded without silently dropping securities"
        )
    predictions = predictions.sort_values(
        ["score", "symbol"], ascending=[False, True], kind="mergesort"
    ).reset_index(drop=True)
    predictions["rank"] = range(1, len(predictions) + 1)
    ranked = portfolio_api.select_top_k(
        predictions,
        top_k=config.portfolio.top_k,
        rebalance_every=1,
        trading_dates=[normalized_day],
        minimum_cross_section=config.evaluation.min_cross_section,
    )
    signal_values = ranked[["symbol", "score", "rank", "target_weight"]]
    # When the CLI uses the real clock, record publication time after the
    # potentially long network/build stages.  If midnight was crossed the
    # run must be reclassified (and cannot silently remain ON_TIME).
    timing = (
        preflight_timing
        if generated_at is not None
        else forward_api.classify_forward_timing(
            signal_date,
            activation_date=activation.activation_date,
            timezone_name=config.forward.timezone,
            market_close_hour=config.forward.market_close_hour,
            market_close_minute=config.forward.market_close_minute,
            reissue_reason=reissue_reason,
        )
    )
    _assert_current_forward_worktree(config, provenance)
    if forward_integrity_api.research_source_sha256(config.repo_root or Path.cwd()) != source:
        raise errors_api.FactorLabError(
            "FactorLab source changed during the forward workflow; no signal was published"
        )
    record = forward_api.record_signals(
        signal_values,
        config.paths.forward_dir / "signals",
        predictions=predictions[["symbol", "score", "rank"]],
        cross_section_size=len(cross_section),
        activation_date=activation.activation_date,
        signal_date=signal_date,
        data_asof=signal_date,
        generated_at=timing.generated_at,
        model_name=config.forward.model_name,
        model_version=model_version,
        model_bundle_sha256=bundle.metadata["content_sha256"],
        dataset_sha256=dataset_sha256,
        git_commit=provenance["git_commit"],
        run_id=run.run_id,
        universe_version=universe_version,
        activation_id=activation.activation_id,
        activation_manifest_sha256=activation.manifest_sha256,
        research_contract_sha256=contract,
        source_sha256=source,
        timeliness=timing.timeliness,
        reissue_reason=timing.reissue_reason,
        version=version,
    )
    run.payload.update(
        {
            "activation_id": activation.activation_id,
            "activation_manifest_sha256": activation.manifest_sha256,
            "research_contract_sha256": contract,
            "source_sha256": source,
            "model": config.forward.model_name,
            "model_version": model_version,
            "model_bundle_sha256": bundle.metadata["content_sha256"],
            "model_training_dataset_sha256": bundle.metadata[
                "source_dataset_sha256"
            ],
            "dataset_sha256": dataset_sha256,
            "universe_version": universe_version,
            "signal_date": signal_date.isoformat(),
            "data_asof": signal_date.isoformat(),
            "timeliness": timing.timeliness,
            "signal_version": record.version,
            "signal_sha256": record.sha256,
            "signal_manifest_sha256": record.manifest_sha256,
            "signal_rows": record.row_count,
            "prediction_sha256": record.predictions_sha256,
            "prediction_rows": record.prediction_row_count,
        }
    )
    run.add_output("forward_signals", record.signals_path)
    run.add_output("forward_signal_manifest", record.manifest_path)
    run.add_output("forward_predictions", record.predictions_path)
    LOGGER.info(
        "Published paper-only %s signal %s/%s with %d holdings and %d predictions",
        timing.timeliness,
        signal_date,
        record.version,
        record.row_count,
        record.prediction_row_count,
    )


def _snapshot_covers(snapshot, start: date, end: date, symbol: str) -> None:
    """Check requested coverage from the *same* verified cache snapshot."""

    if not snapshot.metadata:
        raise errors_api.FactorLabError("Forward evaluation has no verified cache for %s" % symbol)
    cursor = pd.Timestamp(start)
    stop = pd.Timestamp(end)
    intervals = sorted(
        (pd.Timestamp(item["start"]), pd.Timestamp(item["end"]))
        for item in snapshot.metadata.get("covered_ranges", [])
    )
    for left, right in intervals:
        if right < cursor:
            continue
        if left > cursor:
            break
        cursor = max(cursor, right + pd.Timedelta(days=1))
        if cursor > stop:
            return
    raise errors_api.FactorLabError(
        "Forward evaluation cache coverage is incomplete for %s (%s through %s); "
        "update data explicitly before evaluation, no automatic refill is allowed"
        % (symbol, start.isoformat(), end.isoformat())
    )


def _admit_forward_evaluation(config, provider, benchmark, bars, calendar, first, as_of, symbols):
    """Realised labels need financial qualification as well as cache coverage."""
    dates = market_inputs._research_calendar(config, calendar)
    membership = market_inputs._load_verified_membership(config, dates)
    status, listings, _ = universe_status_api.load_verified_security_data(
        config.paths.universe_dir, calendar=calendar, membership=membership,
        universe_sha256=universe_csi500_api.dataframe_sha256(membership),
        expected_provider=config.universe.status_provider,
    )
    return data_admission_api.assert_formal_market_admission(
        provider, membership=membership, calendar=calendar, bars=bars, benchmark=benchmark,
        research_start=config.data.start, research_end=as_of, status=status, listings=listings,
        require_execution=True, required_symbols=symbols,
    )


def command_evaluate_forward(
    config: config_api.ResearchConfig,
    run: reproducibility_api.RunManifest,
    as_of: date,
    *,
    start: Optional[date] = None,
    end: Optional[date] = None,
) -> None:
    """Append mature-label diagnostics for original complete predictions only."""

    from factorlab.forward.evidence import select_forward_prediction_records
    from factorlab.forward.evaluation import evaluate_forward_predictions
    from factorlab.reports.forward import write_forward_evaluation_report

    if type(as_of) is not date:
        raise errors_api.FactorLabError("Forward evaluation --as-of must be a canonical date")
    now = _forward_now()
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise errors_api.FactorLabError("internal forward clock must be timezone-aware")
    now = now.astimezone(ZoneInfo(config.forward.timezone))
    if as_of > now.date():
        raise errors_api.FactorLabError("Forward evaluation --as-of cannot be in the future")
    if as_of == now.date() and (now.hour, now.minute) < (
        config.forward.market_close_hour, config.forward.market_close_minute
    ):
        raise errors_api.FactorLabError("Today's forward evaluation must wait until 15:30 Asia/Shanghai")
    lock_path = config.paths.data_root / ".locks" / "forward-workflow.lock"
    with forward_integrity_api.workflow_lock(lock_path, timeout_seconds=0.0):
        provenance, contract, activation, source = _registered_forward_context(config, run)
        bundle = _load_registered_forward_bundle(config, activation, contract, source)
        first = activation.activation_date if start is None else start
        last = as_of if end is None else end
        if type(first) is not date or type(last) is not date:
            raise errors_api.FactorLabError("Forward evaluation range must contain canonical dates")
        if first < activation.activation_date or first > last or last > as_of:
            raise errors_api.FactorLabError("Forward evaluation range must lie between activation_date and --as-of")
        benchmark_snapshot = market_inputs._load_benchmark_snapshot(config)
        _snapshot_covers(benchmark_snapshot, first, as_of, config.data.benchmark)
        benchmark = benchmark_snapshot.frame.loc[
            benchmark_snapshot.frame["date"].le(pd.Timestamp(as_of))
        ].copy()
        calendar = data_api.TradingCalendar.from_benchmark_bars(benchmark).dates
        if pd.Timestamp(as_of) not in calendar:
            raise errors_api.FactorLabError("Forward evaluation --as-of is not an observed benchmark session")
        evidence = select_forward_prediction_records(
            config.paths.forward_dir / "signals",
            start=first,
            end=last,
            activation_id=activation.activation_id,
            activation_manifest_sha256=activation.manifest_sha256,
            research_contract_sha256=contract,
            source_sha256=source,
            model_name=config.forward.model_name,
            model_version=config.forward.model_version,
            model_bundle_sha256=bundle.metadata["content_sha256"],
            market_close_hour=config.forward.market_close_hour,
            market_close_minute=config.forward.market_close_minute,
            version_policy=config.forward.evaluation_version_policy,
        )
        predictions = evidence.predictions
        signal_dates = pd.DatetimeIndex(pd.to_datetime(predictions["signal_date"].unique()))
        if not signal_dates.isin(calendar).all():
            raise errors_api.FactorLabError("A recorded signal date is not an observed benchmark session")
        symbols = sorted(predictions["symbol"].unique())
        provider = market_inputs._provider(config)
        provider_name = provider.__class__.__name__
        cache = market_inputs._stock_cache(config)
        identities = {
            symbol: (provider_name, provider.cache_source_version(symbol, False))
            for symbol in symbols
        }
        snapshots = {
            symbol: cache.load_snapshot(
                symbol, expected_source=identities[symbol][0],
                expected_source_version=identities[symbol][1],
            )
            for symbol in symbols
        }
        for symbol, snapshot in snapshots.items():
            symbol_start = pd.Timestamp(
                predictions.loc[predictions["symbol"].eq(symbol), "signal_date"].min()
            ).date()
            _snapshot_covers(snapshot, symbol_start, as_of, symbol)
        bar_provenance = data_provenance_api.build_bar_data_provenance(
            config.data.benchmark, benchmark_snapshot, snapshots, identities,
            (provider_name, provider.cache_source_version(config.data.benchmark, True)),
        )
        evaluation_bars = pd.concat([snapshot.frame for snapshot in snapshots.values()], ignore_index=True)
        admission = _admit_forward_evaluation(
            config, provider, benchmark, evaluation_bars, calendar, first, as_of, symbols,
        )
        evaluation = evaluate_forward_predictions(
            predictions,
            evaluation_bars,
            benchmark,
            as_of=as_of,
            holding_days=config.label.holding_days,
            top_k=config.portfolio.top_k,
            minimum_cross_section=config.evaluation.min_cross_section,
            benchmark_symbol=config.data.benchmark,
            include_regime=config.market_regime.enabled,
        )
        expected_dates = calendar[(calendar >= pd.Timestamp(first)) & (calendar <= pd.Timestamp(last))]
        missing_dates = expected_dates.difference(signal_dates)
        report_provenance = {
            **provenance,
            "market_admission": admission,
            "source_sha256": source,
            "research_contract_sha256": contract,
            "activation_id": activation.activation_id,
            "activation_manifest_sha256": activation.manifest_sha256,
            "model_name": config.forward.model_name,
            "model_version": config.forward.model_version,
            "model_bundle_sha256": bundle.metadata["content_sha256"],
            "config": config.to_dict(),
            "bar_data_version": data_provenance_api.bar_data_version(bar_provenance),
            "bar_data_provenance": bar_provenance,
            "signal_start": first.isoformat(),
            "signal_end": last.isoformat(),
            "as_of": as_of.isoformat(),
            "expected_signal_dates": expected_dates.strftime("%Y-%m-%d").tolist(),
            "missing_signal_dates": missing_dates.strftime("%Y-%m-%d").tolist(),
            "selected_rows": len(predictions),
            "version_policy": config.forward.evaluation_version_policy,
        }
        _assert_current_forward_worktree(config, provenance)
        if forward_integrity_api.research_source_sha256(config.repo_root or Path.cwd()) != source:
            raise errors_api.FactorLabError("FactorLab source changed during forward evaluation")
        report = write_forward_evaluation_report(
            evaluation, evidence,
            config.paths.forward_dir / "evaluations" / run.run_id,
            run_id=run.run_id, provenance=report_provenance,
        )
        # Plotting/publication can take time. A changed worktree leaves an
        # unfinalized report, never evidence authorized by a successful run.
        _assert_current_forward_worktree(config, provenance)
        if forward_integrity_api.research_source_sha256(config.repo_root or Path.cwd()) != source:
            raise errors_api.FactorLabError("FactorLab source changed during forward report publication")
        run.payload.update({
            "forward_evaluation_manifest_sha256": report.manifest_sha256,
            "forward_evaluation_artifact_sha256": dict(report.artifact_sha256),
            "forward_evaluation": report_provenance,
        })
        run.add_output("forward_evaluation_report", report.directory)
        run.add_output("forward_evaluation_manifest", report.manifest_path)
        LOGGER.info(
            "Recorded forward evaluation: %d original predictions, %d missing signal dates; %s",
            len(predictions), len(missing_dates), report.directory,
        )
