"""Explicit research-universe selection retains versioned data identities."""
import json
import shutil

import pandas as pd
import pytest

from factorlab.research.cross_sectional_data import load_public_panel
from factorlab.research.data_versions import DataVersionStore
from tests.research.test_research_data_versions import source


@pytest.fixture(params=[False, True], ids=["public-files", "versioned"])
def panel_root(tmp_path, request):
    raw = source(tmp_path, "raw", ["2025-01-01T00:00Z", "2025-01-01T02:00Z"])
    shutil.copytree(raw / "BTCUSDT", raw / "ETHUSDT")
    (raw / "qualification_manifest.json").write_text(json.dumps({"symbols": {
        "BTCUSDT": {"errors": []}, "ETHUSDT": {"errors": ["synthetic receipt"]}}}))
    if request.param:
        store = DataVersionStore(tmp_path / "store")
        receipt = store.update(raw)
        return store.root, receipt["version_id"]
    return raw, None


def test_default_loads_entire_recorded_universe(panel_root):
    root, version = panel_root
    panel = load_public_panel(root, version)
    assert set(panel.bars) == set(panel.funding) == set(panel.metadata) == {"BTCUSDT", "ETHUSDT"}
    assert {record["symbol"] for record in panel.qualification} == {"BTCUSDT", "ETHUSDT"}
    assert pd.isna(panel.bars["BTCUSDT"].close.iloc[1])


def test_subset_loads_only_named_symbol_without_changing_calendar_or_receipts(panel_root):
    root, version = panel_root
    default = load_public_panel(root, version)
    subset = load_public_panel(root, version, symbols=["ETHUSDT"])
    assert list(subset.bars) == list(subset.funding) == list(subset.metadata) == ["ETHUSDT"]
    assert [record["symbol"] for record in subset.qualification] == ["ETHUSDT"]
    assert subset.qualification[0]["collector_errors"] == ["synthetic receipt"]
    pd.testing.assert_frame_equal(subset.bars["ETHUSDT"], default.bars["ETHUSDT"])
    assert subset.source_identity == default.source_identity
    assert subset.data_version == default.data_version


def test_default_empty_manifest_retains_empty_panel_behavior(tmp_path):
    (tmp_path / 'qualification_manifest.json').write_text(json.dumps({'symbols': {}}))
    panel = load_public_panel(tmp_path)
    assert panel.bars == {} and panel.qualification == []


@pytest.mark.parametrize("symbols", [[], ["BTCUSDT", "BTCUSDT"], ["UNKNOWN"], ["BTCUSDT", "UNKNOWN"]])
def test_invalid_symbol_selection_is_rejected(panel_root, symbols):
    root, version = panel_root
    with pytest.raises(ValueError, match="unique names present"):
        load_public_panel(root, version, symbols=symbols)
