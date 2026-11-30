"""Verified market snapshots, point-in-time membership, and cache contracts."""

import hashlib
import io
import json
from pathlib import Path
import re
from typing import Any, Iterable, List
import pandas as pd
import factorlab.config as config_api
import factorlab.data as data_api
import factorlab.data.admission as data_admission_api
import factorlab.data.download_status as data_download_status_api
import factorlab.data.provenance as data_provenance_api
import factorlab.data.providers.base as data_providers_base_api
import factorlab.data.providers.local as data_providers_local_api
import factorlab.errors as errors_api
import factorlab.reproducibility as reproducibility_api
import factorlab.universe.csi500 as universe_csi500_api
from factorlab.application import artifacts
import logging

LOGGER = logging.getLogger("factorlab")


def _provider(config: config_api.ResearchConfig) -> data_providers_base_api.MarketDataProvider:
    if config.data.provider == "local_parquet":
        return data_providers_local_api.LocalParquetProvider(
            config.paths.market_input_root,
            benchmark_symbol=config.data.benchmark,
        )
    if config.data.provider != "akshare":
        raise errors_api.FactorLabError("Unsupported market-data provider")
    return data_api.AKShareProvider(
        benchmark_symbol=config.data.benchmark,
        adjustment=config.data.adjustment,
        retry_count=config.network.max_retries,
        backoff_seconds=config.network.backoff_seconds,
        request_interval=config.network.request_interval_seconds,
        timeout_seconds=config.network.timeout_seconds,
    )


def _benchmark_cache(config: config_api.ResearchConfig) -> data_api.ParquetBarCache:
    return data_api.ParquetBarCache(
        config.paths.benchmark_dir,
        lock_timeout_seconds=config.cache.lock_timeout_seconds,
    )


def _stock_cache(config: config_api.ResearchConfig) -> data_api.ParquetBarCache:
    return data_api.ParquetBarCache(
        config.paths.raw_dir / config.data.provider / "daily",
        lock_timeout_seconds=config.cache.lock_timeout_seconds,
    )


def _download_guard_root(config: config_api.ResearchConfig) -> Path:
    # Never partition fatal evidence by provider: switching source is not repair.
    return config.paths.raw_dir / "download_status"


def _record_fatal_download(
    config: config_api.ResearchConfig, run: reproducibility_api.RunManifest, provider: data_providers_base_api.MarketDataProvider,
    symbol: str, start: Any, end: Any, is_index: bool, error: Exception,
) -> None:
    try:
        source_version = provider.cache_source_version(symbol, is_index)
    except Exception:
        source_version = None  # Explicitly unverifiable, never a fake identity.
    # Keep diagnostics in memory first.  Ledger publication must not depend on
    # a successful rewrite of the separate run manifest (for example on a full
    # disk); an interrupted first ledger write also remains fail-closed.
    run.payload["failures"]["fatal_market_data"] = {
        "symbol": symbol, "error_type": type(error).__name__,
        "error_message": str(error) or type(error).__name__,
    }
    root = _download_guard_root(config)
    run.payload["outputs"]["download_contract_ledger"] = str(root)
    receipt = data_download_status_api.record_fatal(
        root, symbol=symbol, provider_class=type(provider).__name__,
        source_version=source_version, start=start, end=end, run_id=run.run_id,
        git_commit=run.payload["git_commit"], error_type=type(error).__name__,
        error_message=str(error) or type(error).__name__,
    )
    run.payload.setdefault("fatal_download_receipts", []).append(receipt)
    run.add_output("download_contract_ledger", root)


def _update_guarded_bars(
    config: config_api.ResearchConfig, run: reproducibility_api.RunManifest, provider: data_providers_base_api.MarketDataProvider,
    cache: data_api.ParquetBarCache, symbol: str, start: Any, end: Any,
    is_index: bool = False,
) -> pd.DataFrame:
    """Only a fresh, verified fetch can repair an observed fatal contract."""

    pending = [
        item for item in data_download_status_api.list_unresolved(_download_guard_root(config))
        if item["context"]["symbol"] == symbol
    ]
    first, last = pd.Timestamp(start), pd.Timestamp(end)
    if pending:
        first = min([first] + [pd.Timestamp(item["context"]["start"]) for item in pending])
        last = max([last] + [pd.Timestamp(item["context"]["end"]) for item in pending])
    try:
        if not pending:
            return cache.update_from_provider(provider, symbol, first, last, is_index=is_index)
        source = type(provider).__name__
        source_version = provider.cache_source_version(symbol, is_index)
        cache.assert_source_identity(symbol, source=source, source_version=source_version)
        fetch = provider.get_index_bars if is_index else provider.get_daily_bars
        incoming = fetch(symbol, first, last)
        if not isinstance(incoming, pd.DataFrame) or incoming.empty:
            raise errors_api.DataQualityError("Fatal download repair requires a nonempty actual refetch for %s" % symbol)
        if is_index:
            # Validate the actual response, not a merged old cache, before a
            # benchmark repair can clear its receipt.  Old prices must not
            # hide a fresh response missing the required research boundaries.
            _select_benchmark_with_warmup(config, incoming)
        cache.update(symbol, incoming, first, last, source=source, source_version=source_version)
        snapshot = cache.load_snapshot(
            symbol, expected_source=source, expected_source_version=source_version,
        )
        resolved = data_download_status_api.resolve_fatal(
            _download_guard_root(config), symbol=symbol, provider_class=source,
            source_version=source_version, start=first, end=last,
            run_id=run.run_id, git_commit=run.payload["git_commit"],
            expected_fatal_receipt_ids=[item["receipt_id"] for item in pending],
            cache_metadata_sha256=snapshot.metadata_sha256,
            force_refetched=True, schema_verified=True, refetched_rows=len(incoming),
        )
        run.payload.setdefault("resolved_download_receipts", []).extend(resolved)
        run.add_output("download_contract_ledger", _download_guard_root(config))
        return snapshot.frame
    except errors_api.ProviderNetworkError:
        raise  # Stock loop may skip this; never clear earlier fatal receipts.
    except Exception as exc:
        _record_fatal_download(config, run, provider, symbol, first, last, is_index, exc)
        raise


def _resolve_input_path(config: config_api.ResearchConfig, value: str) -> Path:
    """Resolve every imported file from the repository, not the process cwd."""

    try:
        path = Path(value).expanduser()
        root = config.repo_root or Path.cwd()
        return (path if path.is_absolute() else root / path).resolve()
    except (OSError, RuntimeError, ValueError) as exc:
        raise errors_api.FactorLabError("Cannot resolve imported input path %r" % value) from exc


def _benchmark_request_start(config: config_api.ResearchConfig) -> pd.Timestamp:
    """Return a conservative civil date used to discover exact warm-up sessions."""

    research_start = pd.Timestamp(config.data.start)
    warmup = int(config.data.warmup_trading_days)
    if warmup == 0:
        return research_start
    # Fetch more civil days than requested market sessions, then select the
    # exact final N sessions from the returned benchmark calendar.
    estimated_days = (warmup * 365 + 239) // 240 + 60
    return research_start - pd.Timedelta(days=max(366, estimated_days))


def _select_benchmark_with_warmup(
    config: config_api.ResearchConfig, bars: pd.DataFrame
) -> pd.DataFrame:
    """Select exactly N pre-start sessions plus the configured research range.

    Research boundaries are a strict data contract: both configured dates must
    be benchmark trading sessions present in the bars.  This deliberately
    rejects weekend/holiday boundaries instead of silently shortening the
    requested experiment, and also detects a truncated cache at either edge.
    """

    start = pd.Timestamp(config.data.start)
    end = pd.Timestamp(config.data.end)
    available = bars.loc[bars["date"] <= end].sort_values("date", kind="mergesort")
    available_dates = pd.DatetimeIndex(available["date"])
    if start not in available_dates:
        raise errors_api.FactorLabError(
            "Benchmark bars do not contain configured data.start %s; "
            "research boundaries must be benchmark trading sessions and the "
            "cache must cover them" % start.date().isoformat()
        )
    if end not in available_dates:
        raise errors_api.FactorLabError(
            "Benchmark bars do not contain configured data.end %s; "
            "research boundaries must be benchmark trading sessions and the "
            "cache must cover them" % end.date().isoformat()
        )
    research = available.loc[available["date"].between(start, end)]
    prior = available.loc[available["date"] < start]
    warmup = int(config.data.warmup_trading_days)
    if len(prior) < warmup:
        raise errors_api.FactorLabError(
            "Benchmark cache has only %d/%d required warm-up trading sessions"
            % (len(prior), warmup)
        )
    selected_dates = pd.DatetimeIndex(prior["date"].tail(warmup)).append(
        pd.DatetimeIndex(research["date"])
    )
    return available.loc[available["date"].isin(selected_dates)].reset_index(drop=True)


def _download_benchmark_with_warmup(
    config: config_api.ResearchConfig, provider: data_providers_base_api.MarketDataProvider
) -> pd.DataFrame:
    cache = _benchmark_cache(config)
    bars = cache.update_from_provider(
        provider,
        config.data.benchmark,
        _benchmark_request_start(config),
        config.data.end,
        is_index=True,
    )
    return _select_benchmark_with_warmup(config, bars)


def _load_benchmark_with_warmup(config: config_api.ResearchConfig) -> pd.DataFrame:
    return _select_benchmark_with_warmup(config, _load_benchmark_snapshot(config).frame)


def _load_benchmark_snapshot(config: config_api.ResearchConfig):
    """Pin benchmark bars and their evidence to a single cache generation."""

    data_download_status_api.assert_no_unresolved(_download_guard_root(config))
    provider = _provider(config)
    snapshot = _benchmark_cache(config).load_snapshot(
        config.data.benchmark,
        expected_source=provider.__class__.__name__,
        expected_source_version=provider.cache_source_version(
            config.data.benchmark, True
        ),
    )
    if snapshot.frame.empty:
        raise errors_api.FactorLabError(
            "Benchmark cache is empty; run download-data before this command"
        )
    return snapshot


def _research_calendar(
    config: config_api.ResearchConfig, full_calendar: pd.DatetimeIndex
) -> pd.DatetimeIndex:
    start = pd.Timestamp(config.data.start)
    end = pd.Timestamp(config.data.end)
    result = full_calendar[(full_calendar >= start) & (full_calendar <= end)]
    if result.empty:
        raise errors_api.FactorLabError("Benchmark research calendar is empty")
    return result


def _load_verified_membership(
    config: config_api.ResearchConfig, calendar: pd.DatetimeIndex
) -> pd.DataFrame:
    """Read one manifest snapshot and only its immutable PIT artifacts.

    Older schemas remain strictly verified, read-only inputs.  All current
    publishers create generation bundles; canonical aliases do not determine
    the active generation.
    """

    # A successful date echo, member count and content hash do not establish
    # the effective date of a vendor's weekly index snapshot. Reject even
    # previously published BaoStock generations until independently audited
    # effective-membership evidence has a new, explicit source contract.
    if config.universe.provider.lower() == "baostock":
        raise errors_api.PointInTimeUniverseRequiredError(
            universe_csi500_api.BAOSTOCK_PIT_UNVERIFIED_REASON.split(": ", 1)[1]
        )
    manifest_path = config.paths.universe_dir / "manifest.json"
    try:
        manifest = json.loads(manifest_path.read_bytes().decode("utf-8"))
    except (OSError, UnicodeError, ValueError, AttributeError) as exc:
        raise errors_api.PointInTimeUniverseRequiredError("universe manifest is unreadable") from exc
    if not isinstance(manifest, dict):
        raise errors_api.PointInTimeUniverseRequiredError("universe manifest must be a mapping")
    dates = pd.DatetimeIndex(pd.to_datetime(calendar, errors="raise")).normalize()
    source = config.universe.provider.lower()
    if source == "local":
        identity = (
            manifest.get("schema_version"),
            manifest.get("source"),
            manifest.get("source_version"),
        )
        supported_identities = {
            (1, "local-import", "user-pit-daily-import-v1"),
            (2, "local-import", "user-pit-import-v2"),
            (universe_csi500_api.PIT_GENERATION_SCHEMA_VERSION, "local-import", "user-pit-import-v2"),
        }
        if identity not in supported_identities:
            raise errors_api.PointInTimeUniverseRequiredError(
                "unsupported local universe manifest version; re-import the PIT universe"
            )
        expected_identity = {
            "schema_version": identity[0],
            "source": identity[1],
            "source_version": identity[2],
        }
        if identity[0] in {2, universe_csi500_api.PIT_GENERATION_SCHEMA_VERSION}:
            layout = manifest.get("input_layout")
            expected_semantics = {
                "daily": "exact-trading-date-snapshot",
                "inclusive-intervals": "entry_date <= trading_date <= exit_date",
            }
            if layout not in expected_semantics:
                raise errors_api.PointInTimeUniverseRequiredError(
                    "local universe manifest input_layout is invalid"
                )
            if manifest.get("membership_semantics") != expected_semantics[layout]:
                raise errors_api.PointInTimeUniverseRequiredError(
                    "local universe manifest membership_semantics is invalid"
                )
            if manifest.get("daily_sha256") != manifest.get("sha256"):
                raise errors_api.PointInTimeUniverseRequiredError(
                    "local universe manifest daily_sha256 is invalid"
                )
            intervals_digest = manifest.get("intervals_sha256")
            if not artifacts._is_sha256(intervals_digest):
                raise errors_api.PointInTimeUniverseRequiredError(
                    "local universe manifest intervals_sha256 is invalid"
                )
    else:
        raise errors_api.PointInTimeUniverseRequiredError(
            "universe.provider must be baostock or local"
        )
    expected = {
        **expected_identity,
        "index_symbol": config.universe.index_symbol,
        "start": dates.min().strftime("%Y-%m-%d"),
        "end": dates.max().strftime("%Y-%m-%d"),
        "trading_dates": int(dates.nunique()),
        "expected_member_count": int(config.universe.expected_member_count),
    }
    mismatches = [
        name for name, expected_value in expected.items()
        if manifest.get(name) != expected_value
    ]
    if mismatches:
        raise errors_api.PointInTimeUniverseRequiredError(
            "universe manifest mismatch (%s); rebuild the PIT universe"
            % ", ".join(mismatches)
        )
    if source == "local":
        source_file = manifest.get("source_file")
        if not isinstance(source_file, str) or not source_file.strip():
            raise errors_api.PointInTimeUniverseRequiredError(
                "local universe manifest source_file is missing"
            )
        if not artifacts._is_sha256(manifest.get("source_file_sha256")):
            raise errors_api.PointInTimeUniverseRequiredError(
                "local universe manifest source_file_sha256 is invalid"
            )
    try:
        generated_at = pd.Timestamp(manifest.get("generated_at"))
    except (TypeError, ValueError) as exc:
        raise errors_api.PointInTimeUniverseRequiredError(
            "universe manifest generated_at is invalid"
        ) from exc
    if pd.isna(generated_at):
        raise errors_api.PointInTimeUniverseRequiredError(
            "universe manifest generated_at is invalid"
        )
    generation_fields = {
        "generation_id", "daily_file", "intervals_file", "daily_alias",
        "intervals_alias", "daily_file_sha256", "intervals_file_sha256",
    }
    is_generation = manifest.get("schema_version") == universe_csi500_api.PIT_GENERATION_SCHEMA_VERSION
    if is_generation:
        generation_id = manifest.get("generation_id")
        if (
            not isinstance(generation_id, str)
            or re.fullmatch(r"[0-9a-f]{32}", generation_id) is None
            or manifest.get("daily_file") != "csi500_daily.%s.parquet" % generation_id
            or manifest.get("intervals_file") != "csi500_intervals.%s.parquet" % generation_id
            or manifest.get("daily_alias") != universe_csi500_api.PIT_DAILY_ALIAS
            or manifest.get("intervals_alias") != universe_csi500_api.PIT_INTERVALS_ALIAS
        ):
            raise errors_api.PointInTimeUniverseRequiredError(
                "universe manifest contains unexpected generation artifact names"
            )
        if not all(
            artifacts._is_sha256(manifest.get(name))
            for name in ("daily_file_sha256", "intervals_file_sha256")
        ):
            raise errors_api.PointInTimeUniverseRequiredError(
                "universe generation file SHA-256 is invalid"
            )
        daily_path = config.paths.universe_dir / manifest["daily_file"]
        intervals_path = config.paths.universe_dir / manifest["intervals_file"]
    else:
        if generation_fields.intersection(manifest):
            raise errors_api.PointInTimeUniverseRequiredError(
                "legacy universe manifest contains unexpected generation fields"
            )
        daily_path = config.paths.universe_dir / universe_csi500_api.PIT_DAILY_ALIAS
        intervals_path = config.paths.universe_dir / universe_csi500_api.PIT_INTERVALS_ALIAS
    universe_root = config.paths.universe_dir.resolve()
    if any(path.is_symlink() or path.resolve().parent != universe_root for path in (daily_path, intervals_path)):
        raise errors_api.PointInTimeUniverseRequiredError("universe artifact path escapes its root")
    try:
        daily_content = daily_path.read_bytes()
        intervals_content = intervals_path.read_bytes()
    except OSError as exc:
        raise errors_api.PointInTimeUniverseRequiredError(
            "universe daily or intervals artifact is missing or unreadable"
        ) from exc
    if is_generation:
        for name, content in (
            ("daily_file_sha256", daily_content),
            ("intervals_file_sha256", intervals_content),
        ):
            if manifest[name].lower() != hashlib.sha256(content).hexdigest():
                raise errors_api.PointInTimeUniverseRequiredError(
                    "universe %s mismatch" % name
                )
    try:
        raw_membership = pd.read_parquet(io.BytesIO(daily_content))
        intervals = pd.read_parquet(io.BytesIO(intervals_content))
    except Exception as exc:
        raise errors_api.PointInTimeUniverseRequiredError(
            "universe daily or intervals artifact is unreadable"
        ) from exc
    membership = universe_csi500_api.validate_daily_membership(
        raw_membership, calendar, config.universe.expected_member_count
    )
    digest = manifest.get("sha256")
    if not artifacts._is_sha256(digest) or digest.lower() != universe_csi500_api.dataframe_sha256(membership):
        raise errors_api.PointInTimeUniverseRequiredError("universe content hash mismatch")
    daily_digest = manifest.get("daily_sha256")
    if is_generation and not artifacts._is_sha256(daily_digest):
        raise errors_api.PointInTimeUniverseRequiredError(
            "universe generation daily_sha256 is invalid"
        )
    if daily_digest is not None and (
        not artifacts._is_sha256(daily_digest) or daily_digest.lower() != digest.lower()
    ):
        raise errors_api.PointInTimeUniverseRequiredError(
            "universe daily_sha256 does not match the canonical content hash"
        )
    intervals_digest = manifest.get("intervals_sha256")
    if intervals_digest is not None and not artifacts._is_sha256(intervals_digest):
        raise errors_api.PointInTimeUniverseRequiredError(
            "universe intervals_sha256 is invalid"
        )
    if is_generation and not artifacts._is_sha256(intervals_digest):
        raise errors_api.PointInTimeUniverseRequiredError(
            "universe generation intervals_sha256 is invalid"
        )
    expected_intervals = universe_csi500_api.compress_membership_intervals(membership)
    actual_intervals_digest = universe_csi500_api.dataframe_sha256(intervals)
    expected_intervals_digest = universe_csi500_api.dataframe_sha256(expected_intervals)
    if intervals_digest is None:
        intervals_mismatch = (
            actual_intervals_digest != expected_intervals_digest
        )
    else:
        intervals_mismatch = (
            actual_intervals_digest != intervals_digest.lower()
            or expected_intervals_digest != intervals_digest.lower()
        )
    if intervals_mismatch:
        raise errors_api.PointInTimeUniverseRequiredError(
            "universe intervals content hash mismatch"
        )
    membership.attrs["pit_manifest"] = manifest
    return membership


def _load_stock_bars(config: config_api.ResearchConfig, symbols: Iterable[str]) -> pd.DataFrame:
    data_download_status_api.assert_no_unresolved(_download_guard_root(config))
    cache = _stock_cache(config)
    provider = _provider(config)
    parts: List[pd.DataFrame] = []
    missing: List[str] = []
    for symbol in symbols:
        bars = cache.load(
            symbol,
            expected_source=provider.__class__.__name__,
            expected_source_version=provider.cache_source_version(symbol, False),
        )
        if bars.empty:
            missing.append(symbol)
        else:
            parts.append(bars)
    if missing:
        LOGGER.warning("No cached bars for %d member securities", len(missing))
    if not parts:
        raise errors_api.FactorLabError("No stock bars are available; run download-data first")
    return pd.concat(parts, ignore_index=True)


class _PinnedBarInputs(tuple):
    """Keep the existing four-value interface plus the already pinned provider."""

    def __new__(cls, values, provider):
        result = super().__new__(cls, values)
        result.provider = provider
        return result


def _admit_bar_inputs(config, inputs, membership, calendar, *, status=None,
                      listings=None, require_execution=False):
    """Recheck even supplied snapshots; a tuple or receipt is not admission."""
    return data_admission_api.assert_formal_market_admission(
        getattr(inputs, "provider", None), membership=membership, calendar=calendar,
        bars=inputs[1], benchmark=inputs[0], research_start=config.data.start,
        research_end=config.data.end, status=status, listings=listings,
        require_execution=require_execution,
    )


def _load_bar_inputs(config: config_api.ResearchConfig, membership: pd.DataFrame, benchmark_snapshot=None) -> tuple:
    """Pin complete bar inputs, including absent PIT members, before research.

    Full-cache hashes are deliberately conservative: even an append outside
    the research window invalidates prior datasets until they are rebuilt.
    """

    data_download_status_api.assert_no_unresolved(_download_guard_root(config))
    provider = _provider(config)
    source = provider.__class__.__name__
    if benchmark_snapshot is None:
        benchmark_snapshot = _load_benchmark_snapshot(config)
    benchmark = _select_benchmark_with_warmup(config, benchmark_snapshot.frame)
    symbols = membership["symbol"].drop_duplicates().sort_values().tolist()
    cache = _stock_cache(config)
    identities = {
        symbol: (source, provider.cache_source_version(symbol, False))
        for symbol in symbols
    }
    snapshots = {
        symbol: cache.load_snapshot(
            symbol, expected_source=identities[symbol][0],
            expected_source_version=identities[symbol][1],
        )
        for symbol in symbols
    }
    parts = [snapshot.frame for snapshot in snapshots.values() if not snapshot.frame.empty]
    if not parts:
        raise errors_api.FactorLabError("No stock bars are available; run download-data first")
    missing = [symbol for symbol, snapshot in snapshots.items() if snapshot.frame.empty]
    if missing:
        LOGGER.warning("No cached bars for %d member securities", len(missing))
    bars = pd.concat(parts, ignore_index=True)
    provenance = data_provenance_api.build_bar_data_provenance(
        config.data.benchmark, benchmark_snapshot, snapshots, identities,
        (source, provider.cache_source_version(config.data.benchmark, True)),
    )
    pinned = _PinnedBarInputs((benchmark, bars, provenance, data_provenance_api.bar_data_version(provenance)), provider)
    return pinned
