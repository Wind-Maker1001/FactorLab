"""Research artifact publication and diagnostic provenance bindings."""

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Dict
import pandas as pd
import factorlab.dataset.identity as dataset_identity_api
import factorlab.errors as errors_api
import factorlab.reproducibility as reproducibility_api
import factorlab.validation.walk_forward as validation_walk_forward_api


_STAGE_TABLE_ATTRIBUTES = {
    "stage_predictions": "diagnostic_predictions",
    "stage_prediction_daily": "diagnostic_daily",
    "stage_prediction_summary": "diagnostic_summary",
    "stage_prediction_audit": "diagnostic_audit",
}
_STAGE_ARTIFACTS = {
    name + suffix for name in _STAGE_TABLE_ATTRIBUTES for suffix in (".csv", ".parquet")
} | {"stage_ic_comparison.png"}


def _stage_diagnostic_policy() -> Dict[str, Any]:
    return {
        "schema_version": 1,
        "fit_scope": "train_only",
        "train": "TRAIN_IN_SAMPLE:diagnostic_only",
        "validation": "VALIDATION_SELECTION:selection_and_diagnostic",
        "test": "HISTORICAL_TEST:evaluation_only",
        "validation_prediction": "reuse_selected_candidate",
        "test_predictions_per_fold": 1,
        "pooling": "evaluate_each_fold_and_stage_separately",
        "refit_train_plus_validation": False,
    }


def _atomic_parquet(frame: pd.DataFrame, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(".%s.tmp" % destination.name)
    frame.to_parquet(temporary, index=False)
    os.replace(str(temporary), str(destination))


def _atomic_json(payload: Any, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(".%s.tmp" % destination.name)
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    os.replace(str(temporary), str(destination))


def _atomic_csv(frame: pd.DataFrame, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(".%s.tmp" % destination.name)
    frame.to_csv(temporary, index=False)
    os.replace(str(temporary), str(destination))


def _security_manifest_sha256(manifest: Dict[str, Any]) -> str:
    content = json.dumps(
        manifest,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(content).hexdigest()


def _record_security_data_provenance(
    run: reproducibility_api.RunManifest, manifest: Dict[str, Any]
) -> None:
    """Bind the verified status/listing generation to a CLI run manifest."""

    run.payload.update(
        {
            "security_data_version": manifest["security_data_version"],
            "security_data_source": manifest["source"],
            "security_data_source_version": manifest["source_version"],
            "security_data_manifest_sha256": _security_manifest_sha256(manifest),
            "security_status_sha256": manifest["status_sha256"],
            "listing_dates_sha256": manifest["listings_sha256"],
            "security_data_input_sha256": manifest["input_sha256"],
            "security_data_input_files": manifest["input_files"],
        }
    )


def _is_sha256(value: Any) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(character in "0123456789abcdefABCDEF" for character in value)
    )


def _artifact_sha256(directory: Path) -> Dict[str, str]:
    """Hash every regular report artifact using stable POSIX-relative names."""

    root = Path(directory)
    return {
        path.relative_to(root).as_posix(): dataset_identity_api.file_hash(path)
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _stage_manifest_binding(
    result: validation_walk_forward_api.WalkForwardResult,
    output_dir: Path,
    inventory: Dict[str, str],
    dataset_sha256: str,
    universe_version: str,
) -> Dict[str, Any]:
    """Bind complete stage artifacts and actual saved fold models to input IDs."""
    from factorlab.reports.model import ModelReportError, validate_stage_diagnostics
    from factorlab.forward.integrity import assert_no_link_components

    try:
        tables = validate_stage_diagnostics(result)
    except ModelReportError as exc:
        raise errors_api.FactorLabError("Invalid stage diagnostics: %s" % exc) from exc
    if not tables or not _STAGE_ARTIFACTS.issubset(inventory):
        raise errors_api.FactorLabError("Stage diagnostic report artifacts are incomplete")
    if not _is_sha256(dataset_sha256) or not _is_sha256(universe_version):
        raise errors_api.FactorLabError("Stage diagnostics require verified dataset/universe identities")
    root = assert_no_link_components(Path(output_dir))
    models = {}
    for row in tables["stage_prediction_audit"].itertuples(index=False):
        if not isinstance(row.model_path, str) or not _is_sha256(row.saved_model_sha256):
            raise errors_api.FactorLabError("Formal stage diagnostics require saved model evidence")
        model = assert_no_link_components(Path(row.model_path))
        try:
            relative = model.relative_to(root).as_posix()
        except ValueError as exc:
            raise errors_api.FactorLabError("Stage diagnostic model path escapes its artifact root") from exc
        if not relative.startswith("fold_models/") or inventory.get(relative) != row.saved_model_sha256:
            raise errors_api.FactorLabError("Stage diagnostic saved model SHA-256 differs from inventory")
        models[relative] = row.saved_model_sha256
    if len(models) != len(result.fold_summary):
        raise errors_api.FactorLabError("Stage diagnostics must identify one saved model per fold")
    return {
        "schema_version": 1, "policy": _stage_diagnostic_policy(),
        "dataset_sha256": dataset_sha256, "universe_version": universe_version,
        "table_sha256": {name: validation_walk_forward_api.diagnostic_frame_sha256(table) for name, table in tables.items()},
        "table_rows": {name: len(table) for name, table in tables.items()},
        "saved_model_sha256": models,
    }
