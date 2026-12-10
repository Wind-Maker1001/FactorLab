from __future__ import annotations

import json
from pathlib import Path
from typing import Any

"""S02 selection-result boundary; research promotion alone grants no Demo capability."""
from .strategy_package import digest


SCHEMA = 'FACTORLAB_CHAMPION_SELECTION_V1'
EXECUTION = 'binance_usdm_demo_nvda_limit_long_only'


def adapt_selection(selection, manifest):
    """Consume native S02 results, keeping incompatible/no-promotion results inert.

    S02 currently emits A-share research; it must supply a matching Demo research
    execution model before such a winner can be activated on this account.
    """
    if selection.get('schema') != SCHEMA:
        raise ValueError('unsupported Champion Selector contract')
    if selection.get('promoted') is not True:
        return None
    common = selection.get('common', {})
    if (common.get('symbol') != manifest['symbol'] or common.get('execution') != EXECUTION
            or selection.get('source_kind') != 'REAL_CANDIDATE'):
        raise ValueError('research evidence incompatible with Demo execution')
    # Preserve the research tag. This adapter grants no live-money or extra account authority.
    if manifest['evidence'].get('financial_admission') != selection.get('financial_admission'):
        raise ValueError('financial evidence classification was changed')
    selected = selection['selected']
    candidate_id = selected['candidate_id']
    decision = next((d for d in selection['decisions'] if d['candidate_id'] == candidate_id), None)
    evidence = next((c for c in selection['candidates'] if c['candidate']['candidate_id'] == candidate_id), None)
    if (not decision or decision.get('eligible') is not True or decision.get('reasons')
            or not evidence or evidence.get('status') != 'OOS_QUALIFIED'
            or evidence['candidate'] != selected):
        raise ValueError('selected candidate lacks qualified OOS decision')
    test = evidence['stages']['test']
    source_path = selected['strategy']['file'].replace('\\', '/').lstrip('./')
    source_name = source_path.rsplit('/', 1)[-1]
    file_hash = manifest['files'].get(source_path) or manifest['files'].get(source_name)
    required = dict(selection_sha256=digest(selection), candidate_id=candidate_id,
                    run_id=test['run_id'], record_sha256=test['record_sha256'])
    if (test.get('status') != 'SUCCEEDED' or manifest['configuration'] != selected['parameters']
            or file_hash != selected['code_version']
            or any(manifest['evidence'].get(k) != v for k, v in required.items())):
        raise ValueError('selector/package code, configuration or evidence binding mismatch')
    return dict(schema_version=1, decision='PROMOTE', qualified=True, strictly_better=True,
        selection_id=f"{selection['study_id']}:{selection['version']}:{digest(selection)}",
        expected_active=manifest['evidence']['expected_active'],
        package_id=manifest['package_id'], evidence=manifest['evidence'])


def build_s03_release_envelope(
    selection: dict[str, Any],
    *,
    compatibility_by_id: dict[str, dict[str, Any]],
    source_dir: Path,
    output_dir: Path,
    code_commit: str,
    expected_active: str | None = None,
    migration: str = "wait_flat",
) -> dict[str, Any]:
    """Build native S04 FACTORLAB_DECISION_V1 StrategyPackage & verify via adapt_selection + LoadedStrategy."""
    import tempfile

    from factorlab.integrations.binance_futures_trading.champion_release_adapter import adapt_selection
    from factorlab.integrations.binance_futures_trading.strategy_deployment import LEGACY
    from factorlab.integrations.binance_futures_trading.strategy_package import (
        DECISION_INTERFACE,
        build_package,
        digest,
        install_package,
    )
    from factorlab.strategies.loader import LoadedStrategy

    if expected_active is None:
        expected_active = LEGACY

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    selected = selection["selected"]
    cid = selected["candidate_id"]
    compat = compatibility_by_id.get(cid, {})

    if selection.get("promoted") is not True:
        assert adapt_selection(selection, {}) is None
        envelope = {"selection": selection}
        envelope_path = output_dir / f"{selection['study_id']}.candidate.json"
        envelope_path.write_text(json.dumps(envelope, sort_keys=True, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        return {
            "status": "RETAIN_ENVELOPE_WRITTEN",
            "promoted": False,
            "s03_adapter_result": None,
            "envelope_path": str(envelope_path),
            "package_id": None,
        }

    if (
        not compat.get("s03_compatible")
        or not compat.get("s03_entrypoint")
        or compat.get("s03_entrypoint") == "LEGACY_DEMO_GRID_BRIDGE"
        or compat.get("s03_protocol") != DECISION_INTERFACE
    ):
        return {
            "status": "PROMOTED_REQUIRES_S04_RUNTIME_BRIDGE",
            "promoted": True,
            "s03_compatible": False,
            "s04_requirements": compat.get("s04_requirements") or "Native FACTORLAB_DECISION_V1 strategy bridge required",
            "package_id": None,
        }

    spec = compat.get("spec") or {}
    interval_seconds = int(selected["parameters"].get("interval_seconds", 3600))
    if not spec.get("strategy_id") or not spec.get("version") or not spec.get("decision_kind"):
        raise ValueError("missing StrategySpec metadata for native FACTORLAB_DECISION_V1 release package")
    if interval_seconds not in (spec.get("intervals") or []):
        raise ValueError("selected interval_seconds is not declared in frozen StrategySpec.intervals")

    evidence_entry = next(c for c in selection["candidates"] if c["candidate"]["candidate_id"] == cid)
    test_stage = evidence_entry["stages"]["test"]
    source_name = selected["strategy"]["file"].replace("\\", "/").rsplit("/", 1)[-1]
    manifest_draft = {
        "schema_version": 1,
        "interface": DECISION_INTERFACE,
        "environment": "BINANCE_USDM_DEMO",
        "symbol": selection["common"]["symbol"],
        "code_commit": code_commit,
        "strategy_id": str(spec["strategy_id"]),
        "strategy_version": str(spec["version"]),
        "state_version": str(spec.get("state_version", "1")),
        "execution_mode": str(spec["decision_kind"]),
        "interval_seconds": interval_seconds,
        "entrypoint": compat["s03_entrypoint"],
        "files": [source_name],
        "dependencies": [],
        "configuration": selected["parameters"],
        "migration": migration,
        "evidence": {
            "selection_sha256": digest(selection),
            "candidate_id": cid,
            "run_id": test_stage["run_id"],
            "record_sha256": test_stage["record_sha256"],
            "financial_admission": selection["financial_admission"],
            "expected_active": expected_active,
        },
    }
    archive_name = f"{selection['study_id']}-{cid}.zip"
    archive_path = output_dir / archive_name
    if archive_path.exists():
        archive_path.unlink()
    manifest = build_package(source_dir, manifest_draft, archive_path)
    adapted = adapt_selection(selection, manifest)

    # Verify the built package loads cleanly through the real S04 isolated worker & matches StrategySpec.
    with tempfile.TemporaryDirectory(prefix="factorlab-s04-pkg-verify-") as staging:
        release_dir, installed = install_package(archive_path, Path(staging) / "releases")
        loaded = LoadedStrategy.from_strategy_package(release_dir, installed, trusted=True)
        loaded.spec.require(
            symbol=selection["common"]["symbol"],
            interval_seconds=interval_seconds,
            data_types=["closed_bar"],
        )

    envelope = {
        "archive": archive_name,
        "selection": selection,
        "manifest": manifest,
    }
    envelope_path = output_dir / f"{selection['study_id']}.candidate.json"
    envelope_path.write_text(json.dumps(envelope, sort_keys=True, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return {
        "status": "PROMOTE_PACKAGE_BUILT_AND_VERIFIED",
        "promoted": True,
        "s03_compatible": True,
        "protocol": DECISION_INTERFACE,
        "interval_seconds": interval_seconds,
        "execution_mode": str(spec["decision_kind"]),
        "package_id": manifest["package_id"],
        "archive_path": str(archive_path),
        "envelope_path": str(envelope_path),
        "s03_adapter_result": adapted,
    }
