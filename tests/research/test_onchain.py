"""Pinned chain snapshots never turn revision/status timestamps into publication."""
import importlib.util
import json
from pathlib import Path

import pandas as pd
import pytest

from factorlab.data.hub import DataHub
from factorlab.data.hub.research import ResearchDataAdapter
from factorlab.research.data_versions import DataVersionStore
from factorlab.research.onchain import normalize_snapshot


def payload(value='100'):
    return json.dumps({'data': [{'asset': 'btc', 'time': '2022-11-01T00:00:00Z',
        'SplyExNtv': value, 'SplyExNtv-status': 'flash',
        'SplyExNtv-status-time': '2026-04-15T01:34:56Z'}]}).encode()


def test_status_time_is_not_original_publication_and_missing_metrics_remain_missing():
    frame = normalize_snapshot(payload(), '2026-12-04T01:00Z')['BTC']
    assert frame.available_at.iloc[0] == pd.Timestamp('2026-12-04T01:00Z')
    assert frame.AdrActCnt.isna().all()
    assert frame.SplyExNtv.iloc[0] == 100
    assert '2026-04-15' in frame.provider_status.iloc[0]


def test_snapshot_import_pinning_revision_and_hub_cutoff(tmp_path):
    path = Path(__file__).resolve().parents[2] / 'tools/research/import_onchain_snapshot.py'
    spec = importlib.util.spec_from_file_location('import_onchain_snapshot', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    snapshot = tmp_path / 'snapshot.json'
    snapshot.write_bytes(payload())
    root = tmp_path / 'store'
    first = module.import_snapshot(root, snapshot, 'https://community-api.coinmetrics.io/v4/timeseries/asset-metrics',
                                   now=lambda: '2026-12-04T01:00Z')
    snapshot.write_bytes(payload('101'))
    second = module.import_snapshot(root, snapshot, 'https://community-api.coinmetrics.io/v4/timeseries/asset-metrics',
                                    now=lambda: '2026-12-05T01:00Z')
    assert second['parent_version'] == first['version_id']
    assert second['change_kind'] == 'revision'
    assert DataVersionStore(root).check()['version_id'] == second['version_id']
    hub = DataHub({'chain': ResearchDataAdapter(root, first['version_id'])})
    args = dict(symbol='BTC', start='2022-11-01', end='2022-11-01')
    assert hub.read('chain', 'onchain_metrics', **args, knowledge_as_of='2022-11-02T00:00Z').data.empty
    assert hub.read('chain', 'onchain_metrics', **args, knowledge_as_of='2026-12-04T01:00Z').data.empty
    result = hub.read('chain', 'onchain_metrics', **args, knowledge_as_of='2026-12-04T02:00Z')
    assert result.data.SplyExNtv.iloc[0] == 100
    assert result.metadata.field_semantics['SplyExNtv']['unit'] == 'NATIVE_ASSET'
    latest = DataHub({'chain': ResearchDataAdapter(root)})
    assert latest.read('chain', 'onchain_metrics', **args).data.SplyExNtv.iloc[0] == 101
    assert latest.read('chain', 'onchain_metrics', **args, knowledge_as_of='2026-12-04T02:00Z').data.empty


def test_invalid_or_empty_snapshot_rejected():
    with pytest.raises(ValueError, match='empty'):
        normalize_snapshot(b'{"data":[]}', '2026-12-04T00:00Z')
    with pytest.raises(ValueError, match='invalid onchain'):
        normalize_snapshot(payload('-1'), '2026-12-04T00:00Z')
    with pytest.raises(ValueError, match='invalid onchain'):
        normalize_snapshot(payload().replace(b'2022-11-01T00:00', b'2022-11-01T12:00'), '2026-12-04T00:00Z')
