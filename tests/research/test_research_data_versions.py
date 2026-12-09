"""Versioned research imports retain timestamps, receipts, and revision lineage."""
from hashlib import sha256
import json
from pathlib import Path
import importlib.util

import pandas as pd
import pytest

from factorlab.research.cross_sectional_data import load_public_panel
from factorlab.research.data_versions import DataVersionStore
from factorlab.errors import DataQualityError


def source(tmp_path, name, times, closes=None):
    root = tmp_path / name
    directory = root / 'BTCUSDT'
    directory.mkdir(parents=True)
    index = pd.to_datetime(times, utc=True)
    frame = pd.DataFrame({'open_time': index})
    for field in ['open', 'high', 'low', 'close', 'volume', 'quote_volume', 'taker_buy_volume', 'taker_buy_quote_volume']:
        frame[field] = 1.0
    if closes is not None:
        frame['close'] = closes
    frame.to_parquet(directory / 'bars_1h.parquet', index=False)
    pd.DataFrame({'funding_time': index[:1], 'funding_rate': [0.001] if len(index) else [],
                  'mark_price': [1.0] if len(index) else []}).to_parquet(directory / 'funding.parquet', index=False)
    (root / 'qualification_manifest.json').write_text(json.dumps({'symbols': {'BTCUSDT': {'errors': []}}}))
    return root


def test_same_time_funding_types_survive_update_and_panel(tmp_path):
    root = source(tmp_path, 'typed', ['2025-01-01T00:00Z'])
    path = root / 'BTCUSDT' / 'funding.parquet'
    events = pd.DataFrame({'funding_time': pd.to_datetime(['2025-01-01T00:00Z'] * 2),
        'funding_rate': ['.001', '-.002'], 'mark_price': ['100', '200'],
        'rate_type': ['Regular', 'Special']})
    events.to_parquet(path, index=False)
    store = DataVersionStore(tmp_path / 'store')
    first = store.update(root)
    assert first['partitions']['BTCUSDT/funding/2025-01']['rows'] == 2
    assert store.update(root)['version_id'] == first['version_id']
    from factorlab.data.hub.hub import DataHub
    from factorlab.data.hub.research import ResearchDataAdapter
    hub = DataHub({'research': ResearchDataAdapter(store.root)})
    result = hub.read('research', 'funding_rates', symbol='BTCUSDT',
                      start='2025-01-01', end='2025-01-01')
    assert result.metadata.identity_keys == ('symbol', 'funding_time', 'rate_type')
    assert result.data.rate_type.tolist() == ['Regular', 'Special']
    panel = load_public_panel(store.root)
    assert list(panel.funding['BTCUSDT'].rate_type) == ['Regular', 'Special']
    assert list(panel.funding['BTCUSDT'].mark) == [100., 200.]
    from factorlab.research.cross_sectional_data import settled_funding
    with pytest.raises(ValueError, match='vendor economic contract'):
        settled_funding(panel, pd.date_range('2025-01-01', periods=2, freq='h', tz='UTC'))


@pytest.mark.parametrize('rate', ['NaN', 'Infinity', '-Infinity', 'bad'])
def test_import_rejects_invalid_funding_rate(tmp_path, rate):
    root = source(tmp_path, 'invalid', ['2025-01-01T00:00Z'])
    path = root / 'BTCUSDT' / 'funding.parquet'
    events = pd.read_parquet(path)
    events['funding_rate'] = rate
    events.to_parquet(path, index=False)
    with pytest.raises(DataQualityError):
        DataVersionStore(tmp_path / 'store').update(root)


def test_append_revision_and_snapshot_panel(tmp_path):
    store = DataVersionStore(tmp_path / 'store')
    first = store.update(source(tmp_path, 'a', ['2025-01-31T22:00Z', '2025-01-31T23:00Z']))
    second = store.update(source(tmp_path, 'b', ['2025-02-01T00:00Z']))
    assert second['parent_version'] == first['version_id']
    assert second['change_kind'] == 'append'
    assert second['partitions']['BTCUSDT/bars_1h/2025-01'] == first['partitions']['BTCUSDT/bars_1h/2025-01']
    third = store.update(source(tmp_path, 'c', ['2025-01-31T23:00Z'], [2.0]))
    assert third['change_kind'] == 'revision'
    assert third['changed_from'] == '2025-01-31T23:00:00+00:00'
    assert len(load_public_panel(store.root).bars['BTCUSDT']) == 3
    assert load_public_panel(store.root, first['version_id']).bars['BTCUSDT'].close.iloc[-1] == 1
    assert load_public_panel(store.root).bars['BTCUSDT'].close.iloc[1] == 2
    assert store.check()['version_id'] == third['version_id']


def test_publication_rejects_changed_latest_under_lock(tmp_path):
    store = DataVersionStore(tmp_path / 'store')
    first = store.update(source(tmp_path, 'a', ['2025-01-01T00:00Z']), expected_latest=None)
    second = store.update(source(tmp_path, 'b', ['2025-01-01T01:00Z']),
                          expected_latest=first['version_id'])
    pending = source(tmp_path, 'c', ['2025-01-01T02:00Z'])
    with pytest.raises(ValueError, match='active data version changed'):
        store.update(pending, parent=first['version_id'], expected_latest=first['version_id'])
    assert (store.root / 'LATEST').read_text().strip() == second['version_id']
    assert set(store.manifest()['partitions']['BTCUSDT/bars_1h/2025-01']['fields']) >= {'open_time', 'close'}


def test_gaps_are_preserved_and_backfill_is_revision(tmp_path):
    store = DataVersionStore(tmp_path / 'store')
    first = store.update(source(tmp_path, 'a', ['2025-01-01T00:00Z', '2025-01-01T02:00Z']))
    part = first['partitions']['BTCUSDT/bars_1h/2025-01']
    assert part['gaps'] == ['2025-01-01T01:00:00+00:00']
    assert first['coverage']['BTCUSDT']['missing_hours'] == 1
    assert pd.isna(load_public_panel(store.root).bars['BTCUSDT'].close.iloc[1])
    second = store.update(source(tmp_path, 'b', ['2025-01-01T01:00Z']))
    assert second['change_kind'] == 'revision'
    assert second['partitions']['BTCUSDT/bars_1h/2025-01']['gaps'] == []


def test_noop_and_receipt_integrity(tmp_path):
    store = DataVersionStore(tmp_path / 'store')
    root = source(tmp_path, 'a', ['2025-01-01T00:00Z'])
    receipts = root / 'receipts'
    (receipts / 'requests').mkdir(parents=True)
    (receipts / 'raw').mkdir()
    raw = receipts / 'raw' / 'response.json'
    raw.write_bytes(b'[]')
    receipt = dict(status=200, sha256=sha256(b'[]').hexdigest(), raw_path='raw/response.json', endpoint='klines', params={'symbol': 'BTCUSDT'})
    (receipts / 'requests' / 'receipt.json').write_text(json.dumps(receipt))
    first = store.update(root)
    assert store.update(root)['version_id'] == first['version_id']
    assert len([r for r in first['raw_bindings'].values() if r['kind'] == 'receipt']) == 1
    raw.write_bytes(b'[1]')
    assert store.check()['version_id'] == first['version_id']
    binding = next(b for b in first['raw_bindings'].values() if b['kind'] == 'receipt')
    Path(binding['raw_path']).write_bytes(b'[1]')
    with pytest.raises(ValueError, match='raw receipt digest'):
        store.check()


def test_changed_partition_tampering_is_detected(tmp_path):
    store = DataVersionStore(tmp_path / 'store')
    version = store.update(source(tmp_path, 'a', ['2025-01-01T00:00Z']))
    part = next(iter(version['partitions'].values()))
    (store.root / part['path']).write_bytes(b'invalid')
    with pytest.raises(ValueError, match='partition digest'):
        store.check()
    with pytest.raises(ValueError, match='partition digest'):
        load_public_panel(store.root)


def test_replay_avoids_network(tmp_path):
    script = Path(__file__).resolve().parents[2] / 'tools/research/update_research_data.py'
    import sys
    sys.path.insert(0, str(script.parent))
    spec = importlib.util.spec_from_file_location('update_research_data', script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    receipts = tmp_path / 'receipts'
    (receipts / 'requests').mkdir(parents=True)
    (receipts / 'raw').mkdir()
    (receipts / 'raw' / 'page.json').write_text('[]')
    (receipts / 'requests' / 'page.json').write_text(json.dumps(dict(status=200, endpoint='klines', params={'symbol': 'BTCUSDT'}, raw_path='raw/page.json', sha256=sha256(b'[]').hexdigest())))
    client = module.ReusingClient(receipts, max_requests=1, max_seconds=90, replay_only=True)
    assert client.get('klines', {'symbol': 'BTCUSDT'}) == []
    assert client.live.attempts == 0
    with pytest.raises(ValueError, match='no archived'):
        client.get('fundingRate', {'symbol': 'BTCUSDT'})
    (receipts / 'raw' / 'page.json').write_text('[1]')
    with pytest.raises(ValueError, match='raw receipt digest'):
        client.get('klines', {'symbol': 'BTCUSDT'})


def test_transport_error_descriptor_is_preserved(tmp_path):
    store = DataVersionStore(tmp_path / 'store')
    root = source(tmp_path, 'a', ['2025-01-01T00:00Z'])
    requests = root / 'receipts' / 'requests'
    requests.mkdir(parents=True)
    descriptor = dict(status='transport_error', endpoint='klines', params={'symbol': 'FTMUSDT'},
                      error={'type': 'TimeoutError', 'reason': 'read timed out'})
    (requests / 'failure.json').write_text(json.dumps(descriptor))
    report = json.loads((root / 'qualification_manifest.json').read_text())
    report['symbols']['BTCUSDT']['errors'] = [descriptor['error']]
    (root / 'qualification_manifest.json').write_text(json.dumps(report))
    version = store.update(root)
    failure = next(b for b in version['raw_bindings'].values() if b['kind'] == 'receipt')
    assert failure['status'] == 'transport_error'
    assert failure['error'] == descriptor['error']
    assert 'raw_path' not in failure
    assert not any(b['kind'] == 'collection_error' for b in version['raw_bindings'].values())
    assert version['symbols']['BTCUSDT']['qualification'] == report['symbols']['BTCUSDT']
    assert store.check()['version_id'] == version['version_id']


def test_datahub_research_pins_version_and_reads_selected_partitions(tmp_path):
    from factorlab.data.hub.hub import DataHub
    from factorlab.data.hub.research import ResearchDataAdapter
    from factorlab.data.hub.contracts import UnsupportedQueryError
    store = DataVersionStore(tmp_path / 'store')
    first = store.update(source(tmp_path, 'a', ['2025-01-01T00:00Z', '2025-01-01T23:00Z', '2025-02-01T00:00Z']))
    hub = DataHub({'research': ResearchDataAdapter(store.root, first['version_id'])})
    store.update(source(tmp_path, 'b', ['2025-01-02T00:00Z']))
    # Corruption outside the consumed month must not trigger a warehouse scan.
    feb = first['partitions']['BTCUSDT/bars_1h/2025-02']
    (store.root / feb['path']).write_bytes(b'invalid')
    result = hub.read('research', 'hourly_bars', symbol='BTCUSDT', start='2025-01-01', end='2025-01-02')
    assert len(result.data) == 2
    assert result.metadata.data_version == first['version_id']
    assert result.metadata.provider_available_at is None
    assert result.metadata.field_semantics['close']['unit'] == 'USDT'
    funding = hub.read('research', 'funding_rates', symbol='BTCUSDT', start='2025-01-01', end='2025-01-01')
    assert len(funding.data) == 1
    with pytest.raises(UnsupportedQueryError, match='historical knowledge'):
        hub.read('research', 'hourly_bars', symbol='BTCUSDT', start='2025-01-01', end='2025-01-01', knowledge_as_of='2025-01-02T00:00:00Z')
    january = first['partitions']['BTCUSDT/bars_1h/2025-01']
    (store.root / january['path']).write_bytes(b'invalid')
    with pytest.raises(ValueError, match='partition digest'):
        hub.read('research', 'hourly_bars', symbol='BTCUSDT', start='2025-01-01', end='2025-01-01')


def test_concurrent_updates_preserve_both_appends(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    store = DataVersionStore(tmp_path / 'store')
    store.update(source(tmp_path, 'a', ['2025-01-01T00:00Z']))
    inputs = [source(tmp_path, 'b', ['2025-01-01T01:00Z']),
              source(tmp_path, 'c', ['2025-01-01T02:00Z'])]
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(store.update, inputs))
    assert len(load_public_panel(store.root).bars['BTCUSDT']) == 3
    assert any(r['parent_version'] == other['version_id'] for r in results for other in results)


def test_source_relocation_preserves_snapshot(tmp_path):
    store = DataVersionStore(tmp_path / 'store')
    root = source(tmp_path, 'a', ['2025-01-01T00:00Z'])
    version = store.update(root)
    root.rename(tmp_path / 'relocated')
    assert store.check()['version_id'] == version['version_id']


def test_empty_request_coverage_prevents_all_http(tmp_path, monkeypatch):
    import sys
    script = Path(__file__).resolve().parents[2] / 'tools/research/update_research_data.py'
    sys.path.insert(0, str(script.parent))
    spec = importlib.util.spec_from_file_location('update_research_empty', script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    from argparse import Namespace
    store = DataVersionStore(tmp_path / 'store')
    root = source(tmp_path, 'a', [])
    start, end = module.milliseconds('2025-01-01'), module.milliseconds('2025-01-02')
    report = json.loads((root / 'qualification_manifest.json').read_text())
    report['request_coverage'] = {f'BTCUSDT/{d}': [[start, end]] for d in ['bars_1h', 'funding']}
    (root / 'qualification_manifest.json').write_text(json.dumps(report))
    store.update(root)
    def forbidden(*args, **kwargs):
        raise AssertionError('completed empty coverage must not request HTTP')
    monkeypatch.setattr(module.ReusingClient, 'get', forbidden)
    args = Namespace(start='2025-01-01', end='2025-01-02', parent=None, receipts=None,
        max_requests=1, max_seconds=90, replay_only=False, revise=False, symbols=['BTCUSDT'], http_transport='urllib')
    acquired = module.collect(args, store)
    assert json.loads((acquired / 'qualification_manifest.json').read_text())['request_coverage'] == report['request_coverage']
    original = store.manifest()['version_id']
    repeated = module.main(['update', '--root', str(store.root), '--collect', '--symbols', 'BTCUSDT',
                            '--start', '2025-01-01', '--end', '2025-01-02'])
    assert repeated['version_id'] == original


@pytest.mark.parametrize('transport', ['urllib', 'powershell'])
def test_collect_merges_saved_lists_with_new_tuple_ranges(tmp_path, monkeypatch, transport):
    from argparse import Namespace
    script = Path(__file__).resolve().parents[2] / 'tools/research/update_research_data.py'
    monkeypatch.syspath_prepend(str(script.parent))
    spec = importlib.util.spec_from_file_location('update_research_append', script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    store = DataVersionStore(tmp_path / 'store')
    root = source(tmp_path, 'a', [])
    start = module.milliseconds('2025-01-01')
    middle = module.milliseconds('2025-01-02')
    end = module.milliseconds('2025-01-03')
    report = json.loads((root / 'qualification_manifest.json').read_text())
    report['request_coverage'] = {f'BTCUSDT/{d}': [[start, middle]] for d in ['bars_1h', 'funding']}
    (root / 'qualification_manifest.json').write_text(json.dumps(report))
    store.update(root)
    requested = []
    def empty_request(client, endpoint, **kwargs):
        from factorlab.integrations.binance import client as binance
        assert client.client.live.transport is getattr(binance, f'{transport}_transport')
        requested.append((endpoint, kwargs['start'], kwargs['end']))
    from factorlab.research import data_update
    monkeypatch.setattr(data_update, 'paginate', empty_request)
    args = Namespace(start='2025-01-01', end='2025-01-03', parent=None, receipts=None,
        max_requests=2, max_seconds=90, replay_only=False, revise=False, symbols=['BTCUSDT'], http_transport=transport)
    acquired = module.collect(args, store)
    coverage = json.loads((acquired / 'qualification_manifest.json').read_text())['request_coverage']
    assert coverage == {f'BTCUSDT/{d}': [[start, end]] for d in ['bars_1h', 'funding']}
    assert requested == [('klines', middle, end), ('fundingRate', middle, end)]


def test_cross_month_missing_coverage_and_prepend(tmp_path):
    store = DataVersionStore(tmp_path / 'store')
    first = store.update(source(tmp_path, 'a', ['2025-01-31T23:00Z', '2025-03-01T00:00Z']))
    assert first['coverage']['BTCUSDT']['missing_hours'] == 28 * 24
    second = store.update(source(tmp_path, 'b', ['2025-01-31T22:00Z']))
    assert second['change_kind'] == 'revision'
    assert second['changed_from'] == '2025-01-31T22:00:00+00:00'
