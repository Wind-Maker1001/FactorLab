"""Market, universe, and security-data ingestion workflows."""

from contextlib import ExitStack
import json
from pathlib import Path
from typing import Any, Dict, List, Optional
import factorlab.config as config_api
import factorlab.data as data_api
import factorlab.data.download_status as data_download_status_api
import factorlab.data.providers.local as data_providers_local_api
import factorlab.errors as errors_api
import factorlab.reproducibility as reproducibility_api
import factorlab.universe.csi500 as universe_csi500_api
import factorlab.universe.status as universe_status_api
from factorlab.application import artifacts, market_inputs
import logging

LOGGER = logging.getLogger("factorlab")


def command_audit(config: config_api.ResearchConfig, run: reproducibility_api.RunManifest) -> None:
    from factorlab._identity import software_identity
    identity = software_identity()
    if not identity["source_sha256"] or not identity["resource_sha256"]:
        raise errors_api.FactorLabError("Installed software audit resources missing")
    run.payload["architecture_audit"] = identity
    run.payload["formal_admission"] = "FORMAL_ADMISSION_BLOCKED"
    LOGGER.info("FactorLab software identity audited: %d modules; formal admission BLOCKED",
                len(identity["source_sha256"]))


def command_download(config: config_api.ResearchConfig, run: reproducibility_api.RunManifest) -> None:
    provider = market_inputs._provider(config)
    benchmark_cache = market_inputs._benchmark_cache(config)
    pending = data_download_status_api.list_unresolved(market_inputs._download_guard_root(config))
    if any(item["context"]["symbol"] == config.data.benchmark for item in pending):
        bars = market_inputs._update_guarded_bars(
            config, run, provider, benchmark_cache, config.data.benchmark,
            market_inputs._benchmark_request_start(config), config.data.end, is_index=True,
        )
        benchmark = market_inputs._select_benchmark_with_warmup(config, bars)
    else:
        try:
            benchmark = market_inputs._download_benchmark_with_warmup(config, provider)
        except errors_api.ProviderNetworkError:
            raise  # Benchmark is mandatory even for a recoverable network error.
        except Exception as exc:
            market_inputs._record_fatal_download(
                config, run, provider, config.data.benchmark,
                market_inputs._benchmark_request_start(config), config.data.end, True, exc,
            )
            raise
    full_calendar = data_api.TradingCalendar.from_benchmark_bars(benchmark).dates
    calendar = market_inputs._research_calendar(config, full_calendar)
    run.add_output("benchmark", benchmark_cache.data_path(config.data.benchmark))
    LOGGER.info(
        "Benchmark calendar contains %d research and %d warm-up sessions",
        len(calendar),
        len(full_calendar) - len(calendar),
    )

    universe_provider = config.universe.provider.lower()
    status_provider = config.universe.status_provider.lower()
    if universe_provider == "baostock":
        raise errors_api.PointInTimeUniverseRequiredError(
            universe_csi500_api.BAOSTOCK_PIT_UNVERIFIED_REASON.split(": ", 1)[1]
        )
    manifest_path = config.paths.universe_dir / "manifest.json"
    existing_manifest: Dict[str, Any] = {}
    if manifest_path.exists():
        try:
            existing_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            existing_manifest = {}
    published_pit_manifest = existing_manifest
    if universe_provider == "local" and existing_manifest.get("source") != "local-import":
        raise errors_api.PointInTimeUniverseRequiredError(
            "universe.provider=local requires a validated import-universe artifact"
        )

    def open_baostock(stack: ExitStack) -> universe_csi500_api.BaoStockPointInTimeProvider:
        return stack.enter_context(
            universe_csi500_api.BaoStockPointInTimeProvider(
                retry_count=config.network.max_retries,
                backoff_seconds=config.network.backoff_seconds,
                request_interval=config.network.request_interval_seconds,
            )
        )

    status_error: Optional[errors_api.SecurityStatusDataError] = None
    status_failures: List[str] = []
    status_failure_payload: Dict[str, Any] = {"symbols": [], "error": None}
    security_manifest: Optional[Dict[str, Any]] = None
    partial_status_path: Optional[Path] = None
    partial_listings_path: Optional[Path] = None
    with ExitStack() as stack:
        pit_provider: Optional[universe_csi500_api.BaoStockPointInTimeProvider] = None
        if universe_provider == "local":
            membership = market_inputs._load_verified_membership(config, calendar)
            LOGGER.info("Reusing validated local-import PIT universe")
        else:
            pit_provider = open_baostock(stack)
            published_pit_manifest = universe_csi500_api.collect_point_in_time_universe(
                pit_provider,
                config.universe.index_symbol,
                calendar,
                config.paths.universe_dir,
                expected_member_count=config.universe.expected_member_count,
                # BaoStockPointInTimeProvider already owns the configured
                # network retry policy. Retrying the whole snapshot here
                # would multiply attempts (for example 4 x 4 calls).
                retries=0,
                backoff_seconds=config.network.backoff_seconds,
                request_interval_seconds=config.network.request_interval_seconds,
            )
            membership = market_inputs._load_verified_membership(config, calendar)
        symbols = membership["symbol"].drop_duplicates().sort_values().tolist()
        published_pit_manifest = membership.attrs.get("pit_manifest", published_pit_manifest)
        universe_version = universe_csi500_api.dataframe_sha256(membership)
        try:
            _, _, security_manifest = universe_status_api.load_verified_security_data(
                config.paths.universe_dir,
                calendar=full_calendar,
                membership=membership,
                universe_sha256=universe_version,
                expected_provider=status_provider,
            )
            LOGGER.info(
                "Reusing verified %s security-data bundle",
                status_provider,
            )
        except errors_api.SecurityStatusDataError as cache_error:
            if status_provider == "local":
                raise errors_api.SecurityStatusDataError(
                    "status_provider=local requires import-security-data first; %s"
                    % cache_error
                ) from cache_error
            LOGGER.info("Refreshing BaoStock security data: %s", cache_error)
            if pit_provider is None:
                pit_provider = open_baostock(stack)
            status, listings, status_failures = pit_provider.get_security_history(
                symbols, full_calendar.min(), full_calendar.max()
            )
            if status_failures:
                status_error = errors_api.SecurityStatusDataError(
                    "BaoStock status failed for %d/%d symbols; complete bundle not published"
                    % (len(status_failures), len(symbols))
                )
            else:
                try:
                    security_manifest = universe_status_api.publish_security_data(
                        status,
                        listings,
                        output_dir=config.paths.universe_dir,
                        calendar=full_calendar,
                        membership=membership,
                        universe_sha256=universe_version,
                        source="BaoStockPointInTimeProvider",
                        source_version=universe_status_api.BAOSTOCK_SECURITY_SOURCE_VERSION,
                    )
                except errors_api.SecurityStatusDataError as exc:
                    status_error = exc
            if status_error is not None:
                partial_status_path = config.paths.universe_dir / (
                    "security_status.partial.%s.parquet" % run.run_id
                )
                partial_listings_path = config.paths.universe_dir / (
                    "listing_dates.partial.%s.parquet" % run.run_id
                )
                artifacts._atomic_parquet(
                    status,
                    partial_status_path,
                )
                artifacts._atomic_parquet(
                    listings,
                    partial_listings_path,
                )
                status_failure_payload = {
                    "symbols": status_failures,
                    "error": str(status_error),
                    "partial_status": str(partial_status_path),
                    "partial_listings": str(partial_listings_path),
                }
                run.add_failures(
                    "security_status",
                    status_failure_payload,
                )

    run.payload["universe_version"] = universe_version
    run.add_output("universe", config.paths.universe_dir / published_pit_manifest.get("daily_file", universe_csi500_api.PIT_DAILY_ALIAS))
    run.add_output("universe_intervals", config.paths.universe_dir / published_pit_manifest.get("intervals_file", universe_csi500_api.PIT_INTERVALS_ALIAS))
    status_failure_path = config.paths.universe_dir / "status_failures.json"
    if security_manifest is not None and status_error is None:
        status_failure_payload = {
            "symbols": [],
            "error": None,
            "security_data_version": security_manifest["security_data_version"],
        }
    artifacts._atomic_json(status_failure_payload, status_failure_path)
    run.add_output("status_failures", status_failure_path)
    if status_error is not None:
        if partial_status_path is not None:
            run.add_output("partial_security_status", partial_status_path)
        if partial_listings_path is not None:
            run.add_output("partial_listing_dates", partial_listings_path)
    if security_manifest is not None:
        artifacts._record_security_data_provenance(run, security_manifest)
        run.add_output(
            "security_status",
            config.paths.universe_dir / "security_status.parquet",
        )
        run.add_output(
            "listing_dates", config.paths.universe_dir / "listing_dates.parquet"
        )
        run.add_output(
            "security_data_manifest",
            config.paths.universe_dir / "security_data_manifest.json",
        )

    cache = market_inputs._stock_cache(config)
    failures: Dict[str, str] = {}
    failure_path = config.paths.raw_dir / config.data.provider / "failed_symbols.json"

    def publish_failures() -> None:
        artifacts._atomic_json(failures, failure_path)
        run.add_failures("market_data", failures)
        run.add_output("failed_symbols", failure_path)

    for number, symbol in enumerate(symbols, start=1):
        try:
            market_inputs._update_guarded_bars(
                config, run, provider, cache, symbol,
                full_calendar.min(), full_calendar.max(),
            )
        except errors_api.ProviderNetworkError as exc:
            failures[symbol] = str(exc)
            LOGGER.warning("Market data failed for %s: %s", symbol, exc)
        except Exception as exc:
            failures[symbol] = str(exc)
            publish_failures()
            LOGGER.error("Fatal market-data contract for %s: %s", symbol, exc)
            raise
        if number % 25 == 0 or number == len(symbols):
            LOGGER.info("Downloaded/checked %d/%d securities", number, len(symbols))
    publish_failures()
    pending = data_download_status_api.list_unresolved(market_inputs._download_guard_root(config))
    run.payload["unresolved_download_receipts"] = [item["receipt_id"] for item in pending]
    if pending:
        run.add_output("download_contract_ledger", market_inputs._download_guard_root(config))
        LOGGER.warning(
            "Download scan finished with %d unresolved fatal receipt(s); "
            "research commands remain blocked even when old caches exist",
            len(pending),
        )
    LOGGER.info("Market data completed with %d failed symbols", len(failures))
    if status_error is not None:
        raise status_error


def command_import_universe(
    config: config_api.ResearchConfig, run: reproducibility_api.RunManifest, input_path: str
) -> None:
    if config.universe.provider.lower() != "local":
        raise errors_api.PointInTimeUniverseRequiredError(
            "import-universe requires universe.provider=local"
        )
    try:
        benchmark = market_inputs._load_benchmark_with_warmup(config)
    except errors_api.FactorLabError:
        provider = market_inputs._provider(config)
        benchmark = market_inputs._download_benchmark_with_warmup(config, provider)
    full_calendar = data_api.TradingCalendar.from_benchmark_bars(benchmark).dates
    calendar = market_inputs._research_calendar(config, full_calendar)
    manifest = universe_csi500_api.import_point_in_time_universe(
        market_inputs._resolve_input_path(config, input_path),
        config.paths.universe_dir,
        calendar,
        expected_member_count=config.universe.expected_member_count,
        index_symbol=config.universe.index_symbol,
    )
    run.payload["universe_version"] = manifest["sha256"]
    run.payload["universe_input_layout"] = manifest["input_layout"]
    run.payload["universe_source_file_sha256"] = manifest["source_file_sha256"]
    run.add_output("universe", config.paths.universe_dir / manifest.get("daily_file", universe_csi500_api.PIT_DAILY_ALIAS))
    run.add_output(
        "universe_intervals",
        config.paths.universe_dir / manifest.get("intervals_file", universe_csi500_api.PIT_INTERVALS_ALIAS),
    )
    run.add_output("universe_manifest", config.paths.universe_dir / "manifest.json")
    LOGGER.info("Imported and validated %d PIT sessions", manifest["trading_dates"])


def command_import_market_data(
    config: config_api.ResearchConfig,
    run: reproducibility_api.RunManifest,
    stock_path: str,
    benchmark_path: str,
    source: str,
    source_version: str,
    qualification_manifest: Optional[str] = None,
) -> None:
    """Publish a verified static local snapshot without contacting any vendor."""

    if config.data.provider != "local_parquet" or config.paths.market_input_root is None:
        raise errors_api.FactorLabError(
            "import-market-data requires local_parquet and paths.market_input_root"
        )
    qualification_args = {}
    if qualification_manifest is not None:
        qualification_args["qualification_manifest"] = market_inputs._resolve_input_path(config, qualification_manifest)
    manifest = data_providers_local_api.publish_local_market_data(
        market_inputs._resolve_input_path(config, stock_path),
        market_inputs._resolve_input_path(config, benchmark_path),
        config.paths.market_input_root, source, source_version,
        benchmark_symbol=config.data.benchmark,
        **qualification_args,
    )
    run.payload["market_data_bundle_version"] = manifest["bundle_version"]
    run.payload["market_data_bundle_manifest"] = manifest
    run.add_output(
        "market_data_manifest", config.paths.market_input_root / "manifest.json"
    )
    for role in ("stocks", "benchmark"):
        run.add_output(
            "market_data_" + role,
            config.paths.market_input_root / manifest[role + "_file"],
        )
    if manifest["schema_version"] == 2:
        run.payload["market_data_qualification"] = manifest["qualification_report"]
        run.add_output("market_qualification_manifest",
                       config.paths.market_input_root / manifest["qualification_dir"] / "manifest.json")
    LOGGER.info("Local market-data snapshot published: %s", manifest["bundle_version"])


def command_import_security_data(
    config: config_api.ResearchConfig,
    run: reproducibility_api.RunManifest,
    status_path: str,
    listings_path: str,
) -> None:
    """Import one complete local status/listing bundle without BaoStock."""

    if config.universe.status_provider.lower() != "local":
        raise errors_api.SecurityStatusDataError(
            "import-security-data requires universe.status_provider=local"
        )
    try:
        benchmark = market_inputs._load_benchmark_with_warmup(config)
    except errors_api.FactorLabError:
        provider = market_inputs._provider(config)
        benchmark = market_inputs._download_benchmark_with_warmup(config, provider)
    full_calendar = data_api.TradingCalendar.from_benchmark_bars(benchmark).dates
    research_calendar = market_inputs._research_calendar(config, full_calendar)
    membership = market_inputs._load_verified_membership(config, research_calendar)
    universe_version = universe_csi500_api.dataframe_sha256(membership)
    manifest = universe_status_api.import_security_data(
        market_inputs._resolve_input_path(config, status_path),
        market_inputs._resolve_input_path(config, listings_path),
        output_dir=config.paths.universe_dir,
        calendar=full_calendar,
        membership=membership,
        universe_sha256=universe_version,
    )
    run.payload["universe_version"] = universe_version
    artifacts._record_security_data_provenance(run, manifest)
    status_failure_path = config.paths.universe_dir / "status_failures.json"
    artifacts._atomic_json(
        {
            "symbols": [],
            "error": None,
            "security_data_version": manifest["security_data_version"],
        },
        status_failure_path,
    )
    run.add_output(
        "security_status", config.paths.universe_dir / "security_status.parquet"
    )
    run.add_output(
        "listing_dates", config.paths.universe_dir / "listing_dates.parquet"
    )
    run.add_output(
        "security_data_manifest",
        config.paths.universe_dir / "security_data_manifest.json",
    )
    run.add_output("status_failures", status_failure_path)
    LOGGER.info(
        "Imported verified security data: %d rows for %d symbols",
        manifest["status_rows"],
        manifest["symbols"],
    )
