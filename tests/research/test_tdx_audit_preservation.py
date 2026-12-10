"""Filesystem counterexamples only; synthetic files certify no financial data."""

import json
from pathlib import Path

import pytest

import factorlab.data.tdx_evidence as audit


@pytest.mark.parametrize("mutation", ["modify", "delete", "output_only"])
def test_actual_audit_snapshot_protects_existing_siblings(tmp_path, monkeypatch, mutation):
    private = tmp_path / "private"
    run = private / "results/diagnostics/tdx-data-quality-audit/new-run"
    run.mkdir(parents=True)
    sibling = run / "old-review.json"
    sibling.write_bytes(b"historical receipt")
    output = run / "asset-audit"
    roots = [private]
    snapshot = audit.stat_inventory
    observed = dict(roots=roots, exclude=output, before=snapshot(roots, output))
    output.mkdir()
    if mutation == "modify":
        sibling.write_bytes(b"modified historical receipt; a different size")
    elif mutation == "delete":
        sibling.unlink()
    (output / "new-output.json").write_text(json.dumps({"new": True}), encoding="utf-8")
    after = snapshot(observed["roots"], observed["exclude"])
    changed = sorted(k for k, value in observed["before"].items() if after.get(k) != value)
    assert str(sibling) in observed["before"], "existing sibling omitted from actual audit snapshot"
    assert observed["exclude"] == output
    assert changed == ([] if mutation == "output_only" else [str(sibling)])
    assert all(output not in Path(name).parents for name in after)
    result = audit.preservation_result(observed["before"], after)
    assert result["changed"] == changed
    assert result["status"] == ("PASS" if mutation == "output_only" else "FAIL")
