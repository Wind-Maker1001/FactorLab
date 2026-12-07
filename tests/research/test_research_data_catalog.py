import csv
import json
from pathlib import Path
from unittest.mock import patch
import zipfile

import pytest

from factorlab.experiments.research_data_catalog import AssetCatalog


def inventory(path, rows):
    with path.open('w', newline='', encoding='utf-8') as stream:
        writer = csv.DictWriter(stream, fieldnames=['source', 'asset', 'table', 'member'])
        writer.writeheader()
        writer.writerows(rows)


def row(asset='data.csv', source='provider', member=''):
    return dict(source=source, asset=asset, table='bars', member=member)


@pytest.mark.parametrize('registered_file', [False, True])
def test_catalog_license_metadata_exact_sources_and_refresh(tmp_path, registered_file):
    def write_csv(name, columns, rows):
        with (tmp_path / name).open('w', encoding='utf-8', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=columns)
            writer.writeheader()
            writer.writerows(rows)

    source_rows = [dict(source_id=f'src_{i}', source=source, logical_table='prices',
                        raw_path=str(tmp_path / f'{i}.zip'), license_scope='', license_verified='')
                   for i, source in enumerate(['CSMAR Raw', 'CSMAR', '', 'Unmatched'])]
    write_csv('sources_manifest.csv', source_rows[0].keys(), source_rows)
    write_csv('dataset_registry.csv', ['dataset_id', 'source', 'logical_table', 'license_scope',
                                     'license_verified'],
              [dict(dataset_id='ds_1', source='CSMAR Raw', logical_table='prices',
                    license_scope='DECLARED_RESTRICTION', license_verified='False')])
    catalog = AssetCatalog(tmp_path / 'index.sqlite')
    catalog.register('root', 'catalog', tmp_path / 'sources_manifest.csv' if registered_file else tmp_path)
    assert catalog.refresh()['roots'][0]['assets'] == 5

    assessment = dict(source='CSMAR Raw', observed_scope='Written authorization required',
                      authority='Embedded notice', applicability_to_current_user='UNCONFIRMED',
                      license_is_granted='False', pit_status='PIT_UNVERIFIED',
                      admission_status='FORMAL_ADMISSION_BLOCKED', money_status='NO LIVE MONEY')
    write_csv('license_scope_assessment.csv', assessment.keys(),
              [assessment, dict(assessment, source='', license_is_granted='True')])
    evidence = dict(source='CSMAR Raw', path='E:\\CSMAR Raw\\archive.zip',
                    member='copyright.pdf', sha256='abc', text='Authorization required, including research')
    evidence_path = tmp_path / 'license_evidence.json'
    evidence_path.write_text(json.dumps(dict(records=[evidence, dict(evidence, source='')])))
    assert catalog.refresh()['roots'][0]['state'] == 'REFRESHED'
    assets = list(catalog.iter_assets())
    assert len(assets) == 5
    for asset in assets:
        if asset['source'] == 'CSMAR Raw':
            assert asset['rights']['assessments'] == [assessment]
            assert asset['rights']['evidence'] == [evidence]
            assert asset['rights'].get('license_is_granted') is None
            assert asset['qualification']['pit_status'] is None
            assert [Path(entry['manifest']).name for entry in asset['provenance']] == [
                'sources_manifest.csv' if asset['origin_asset_id'].startswith('src_')
                else 'dataset_registry.csv', 'license_scope_assessment.csv', 'license_evidence.json']
        else:
            assert asset['rights'] == dict(scope='', verified='')
            assert asset['license'] is None
    dataset = next(asset for asset in assets if asset['origin_asset_id'] == 'ds_1')
    assert dataset['license'] == 'DECLARED_RESTRICTION'
    assert dataset['rights']['verified'] == 'False'
    assert catalog.refresh()['roots'][0]['state'] == 'UNCHANGED'

    evidence['text'] = 'Changed declared notice with no grant'
    evidence_path.write_text(json.dumps(dict(records=[evidence])))
    assert catalog.refresh()['roots'][0]['state'] == 'REFRESHED'
    assert next(a for a in catalog.iter_assets() if a['source'] == 'CSMAR Raw')['rights']['evidence'] == [evidence]
    assessment['observed_scope'] = 'Changed restriction'
    write_csv('license_scope_assessment.csv', assessment.keys(), [assessment])
    assert catalog.refresh()['roots'][0]['state'] == 'REFRESHED'
    assert next(a for a in catalog.iter_assets() if a['source'] == 'CSMAR Raw')['rights']['assessments'] == [assessment]
    evidence_path.unlink()
    (tmp_path / 'license_scope_assessment.csv').unlink()
    assert catalog.refresh()['roots'][0]['state'] == 'REFRESHED'
    assert all('evidence' not in a['rights'] and 'assessments' not in a['rights']
               for a in catalog.iter_assets())


def test_query_missing_cache_is_read_only(tmp_path):
    catalog = AssetCatalog(tmp_path / 'absent' / 'index.sqlite')
    with pytest.raises(ValueError, match='Catalog index is absent'):
        catalog.query()
    assert not catalog.path.parent.exists()
    with pytest.raises(PermissionError):
        AssetCatalog(catalog.path, readonly=True).register('x', 'inventory', tmp_path)


def test_warm_refresh_never_parses_or_opens_payload(tmp_path):
    manifest = tmp_path / 'inventory.csv'
    inventory(manifest, [row()])
    catalog = AssetCatalog(tmp_path / 'cache.sqlite')
    catalog.register('root', 'inventory', manifest, asset_root=tmp_path / 'payload')
    original = Path.open

    def guarded(path, *args, **kwargs):
        assert path == manifest
        return original(path, *args, **kwargs)

    with patch.object(Path, 'open', guarded):
        catalog.refresh()
    with patch.object(catalog, '_records', side_effect=AssertionError('reparsed')):
        assert catalog.refresh()['roots'][0]['state'] == 'UNCHANGED'
        assert len(catalog.query()['assets']) == 1


def test_migration_preserves_identity_and_multi_root_collisions(tmp_path):
    manifest = tmp_path / 'inventory.csv'
    inventory(manifest, [row(), row('other.csv', source='other')])
    catalog = AssetCatalog(tmp_path / 'cache.sqlite')
    for root in ('a', 'b'):
        catalog.register(root, 'inventory', manifest, asset_root=tmp_path / 'old')
    catalog.refresh()
    before = {a['asset_id'] for a in catalog.iter_assets()}
    catalog.register('a', 'inventory', manifest, asset_root=tmp_path / 'new')
    catalog.refresh('a')
    assert {a['asset_id'] for a in catalog.iter_assets()} == before
    assert len(catalog.query(source='provider')['assets']) == 2
    assert len(catalog.query(limit=1)['assets']) == 1
    assert catalog.query(limit=1)['next_offset'] == 1
    assert str(tmp_path / 'new') in next(catalog.iter_assets())['location']['path']


def test_offline_preserves_records_and_restoration(tmp_path):
    manifest = tmp_path / 'inventory.csv'
    inventory(manifest, [row()])
    catalog = AssetCatalog(tmp_path / 'cache.sqlite')
    catalog.register('root', 'inventory', manifest, asset_root=tmp_path)
    catalog.refresh()
    parked = manifest.with_suffix('.offline')
    manifest.rename(parked)
    assert catalog.refresh()['roots'][0]['state'] == 'UNAVAILABLE'
    assert catalog.query()['assets'][0]['accessibility'] == 'ACCESS_UNAVAILABLE'
    parked.rename(manifest)
    catalog.refresh()
    assert catalog.query()['assets'][0]['root_available'] is True


def test_failed_import_rolls_back_deletion_then_valid_deletion(tmp_path):
    manifest = tmp_path / 'inventory.csv'
    inventory(manifest, [row(), row('second.csv')])
    catalog = AssetCatalog(tmp_path / 'cache.sqlite')
    catalog.register('root', 'inventory', manifest, asset_root=tmp_path)
    catalog.refresh()
    inventory(manifest, [row('replacement.csv'), row('')])
    with pytest.raises(ValueError):
        catalog.refresh(force=True)
    assert len(catalog.query()['assets']) == 2
    inventory(manifest, [row()])
    catalog.refresh(force=True)
    assert len(catalog.query()['assets']) == 1
    catalog.rebuild()
    assert len(catalog.query()['assets']) == 1


def test_v2_selected_zip_member_check(tmp_path):
    archive = tmp_path / 'sample.zip'
    with zipfile.ZipFile(archive, 'w') as target:
        target.writestr('chosen.csv', 'value\n1\n')
        target.writestr('unrelated.csv', 'ignored')
    with (tmp_path / 'files.csv').open('w', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerows([['source', 'relative_path', 'absolute_path'], ['vendor', archive.name, str(archive)]])
    with (tmp_path / 'archive_preview.csv').open('w', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerows([['source', 'archive', 'member'], ['vendor', str(archive), 'chosen.csv']])
    catalog = AssetCatalog(tmp_path / 'cache.sqlite')
    catalog.register('root', 'inventory_v2', tmp_path)
    with patch.object(zipfile, 'ZipFile', side_effect=AssertionError('payload opened')):
        catalog.refresh()
        assets = catalog.query()['assets']
    member = next(a for a in assets if a['location']['member'])
    assert member['accessibility'] == 'NOT_CHECKED'
    observed = catalog.check_access([member['asset_id']])['assets'][0]
    assert observed['accessibility'] == 'READABLE'
    cached = next(a for a in catalog.iter_assets() if a['asset_id'] == member['asset_id'])
    assert cached['accessibility'] == 'READABLE'
    assert cached['checked_at'] == observed['checked_at']
    assert cached['root_registered'] is True
    assert cached['root_available'] is True
    archive.unlink()
    catalog.check_access([member['asset_id']])
    assert next(a for a in catalog.iter_assets() if a['asset_id'] == member['asset_id'])['accessibility'] == 'MISSING'
    with pytest.raises(ValueError):
        catalog.check_access(['x'] * 101)


def test_access_denied_persisted_and_offline_overrides_readable(tmp_path):
    manifest = tmp_path / 'inventory.csv'
    payload = tmp_path / 'data.csv'
    payload.write_text('value')
    inventory(manifest, [row()])
    catalog = AssetCatalog(tmp_path / 'cache.sqlite')
    catalog.register('root', 'inventory', manifest, asset_root=tmp_path)
    catalog.refresh()
    identity = catalog.query()['assets'][0]['asset_id']
    with patch.object(Path, 'open', side_effect=PermissionError('denied')):
        catalog.check_access([identity])
    assert catalog.query()['assets'][0]['accessibility'] == 'PERMISSION_DENIED'
    catalog.check_access([identity])
    assert catalog.query()['assets'][0]['accessibility'] == 'READABLE'
    with pytest.raises(PermissionError):
        AssetCatalog(catalog.path, readonly=True).check_access([identity])
    manifest.unlink()
    catalog.refresh()
    asset = catalog.query()['assets'][0]
    assert asset['accessibility'] == 'ACCESS_UNAVAILABLE'
    assert asset['root_available'] is False
    assert asset['root_registered'] is True
    assert asset['checked_at']


def version_manifest(root, symbol, *, dataset_sources=None):
    from factorlab.research.data_versions import _json
    from hashlib import sha256
    payload = dict(source_identity=dict(provider='vendor', frequency='1h'),
                   symbols={symbol: {}}, partitions={f'{symbol}/bars_1h/2026-01':
                   dict(first='2026-01-01', last='2026-01-02', path='no-payload.parquet')})
    if dataset_sources is not None:
        payload['dataset_sources'] = dataset_sources
    version = sha256(_json(payload).encode()).hexdigest()
    (root / 'versions').mkdir(exist_ok=True)
    (root / 'versions' / (version + '.json')).write_text(json.dumps(dict(payload, version_id=version)))
    (root / 'LATEST').write_text(version)
    return version


def test_versions_pin_manifest_and_track_latest(tmp_path):
    root = tmp_path / 'versions-root'
    root.mkdir()
    first = version_manifest(root, 'AAA')
    catalog = AssetCatalog(tmp_path / 'cache.sqlite')
    catalog.register('pinned', 'version_store', root, version=first)
    catalog.register('latest', 'version_store', root)
    catalog.refresh()
    second = version_manifest(root, 'BBB')
    result = catalog.refresh()
    assert {r['root_id']: r['state'] for r in result['roots']} == {'latest': 'REFRESHED', 'pinned': 'UNCHANGED'}
    assert {a['catalog_root']: a['version'] for a in catalog.iter_assets()} == {'pinned': first, 'latest': second}
    assert all(a['fields'] is None for a in catalog.iter_assets())
    assert all(a['dataset_id'] == 'bars_1h' and a['frequency'] == '1h' for a in catalog.iter_assets())


@pytest.mark.parametrize('change', ['path', 'kind', 'asset_root', 'version', 'metadata'])
def test_changed_registration_invalidates_prior_import(tmp_path, change):
    manifest = tmp_path / 'inventory.csv'
    inventory(manifest, [row()])
    catalog = AssetCatalog(tmp_path / 'cache.sqlite')
    registration = dict(root_id='root', kind='inventory', path=manifest, asset_root=tmp_path)
    catalog.register(**registration)
    catalog.refresh()
    identity = catalog.query()['assets'][0]['asset_id']
    registration[change] = dict(path=tmp_path / 'missing.csv', kind='inventory_v2',
                               asset_root=tmp_path / 'relocated', version='new',
                               metadata={'license': 'new'})[change]
    catalog.register(**registration)
    assert catalog.query()['assets'] == []
    root = catalog.roots()[0]
    assert root['available'] is None
    assert root['refreshed_at'] is None
    with pytest.raises(ValueError, match='Unknown catalog asset'):
        catalog.check_access([identity])
    if change == 'path':
        assert catalog.refresh()['roots'][0]['state'] == 'UNAVAILABLE'
    elif change == 'kind':
        with pytest.raises(FileNotFoundError):
            catalog.refresh()
    else:
        assert catalog.refresh()['roots'][0]['state'] == 'REFRESHED'


def test_identical_registration_retains_offline_records(tmp_path):
    manifest = tmp_path / 'inventory.csv'
    inventory(manifest, [row()])
    catalog = AssetCatalog(tmp_path / 'cache.sqlite')
    catalog.register('root', 'inventory', manifest, asset_root=tmp_path)
    catalog.refresh()
    manifest.unlink()
    catalog.register('root', 'inventory', manifest, asset_root=tmp_path)
    catalog.refresh()
    assert catalog.query()['assets'][0]['accessibility'] == 'ACCESS_UNAVAILABLE'


def test_metadata_overrides_defaults_and_record_claims_override_metadata(tmp_path):
    manifest = tmp_path / 'inventory.csv'
    inventory(manifest, [row()])
    catalog = AssetCatalog(tmp_path / 'cache.sqlite')
    metadata = dict(units={'price': 'USD'}, qualification={'custom': True},
                    provenance=['registration'], accessibility='DECLARED', evidence='OPERATOR')
    catalog.register('root', 'inventory', manifest, asset_root=tmp_path, metadata=metadata)
    catalog.refresh()
    asset = catalog.query()['assets'][0]
    assert asset['units'] == metadata['units']
    assert asset['accessibility'] == 'DECLARED'
    assert asset['evidence'] == 'OPERATOR'
    assert asset['qualification'] == {'stable_identity': None, 'historical_pit': None}
    assert asset['provenance'][0]['manifest'] == str(manifest)


def test_relative_inventory_requires_explicit_root_even_when_cwd_has_payload(tmp_path, monkeypatch):
    manifest = tmp_path / 'inventory.csv'
    inventory(manifest, [row()])
    (tmp_path / 'data.csv').write_text('not an authoritative locator')
    monkeypatch.chdir(tmp_path)
    catalog = AssetCatalog(tmp_path / 'cache.sqlite')
    catalog.register('root', 'inventory', manifest)
    with pytest.raises(ValueError, match='explicit asset_root'):
        catalog.refresh()
    assert catalog.query()['assets'] == []
    catalog.register('root', 'inventory', manifest, asset_root=tmp_path / 'payload')
    catalog.refresh()
    assert catalog.query()['assets'][0]['location']['path'] == str(tmp_path / 'payload' / 'data.csv')


def test_absolute_inventory_locator_needs_no_root(tmp_path):
    manifest = tmp_path / 'inventory.csv'
    payload = tmp_path / 'data.csv'
    inventory(manifest, [row(str(payload))])
    catalog = AssetCatalog(tmp_path / 'cache.sqlite')
    catalog.register('root', 'inventory', manifest)
    catalog.refresh()
    assert catalog.query()['assets'][0]['location']['path'] == str(payload)


def test_version_metric_units_and_authoritative_payload_root(tmp_path):
    root = tmp_path / 'store'
    root.mkdir()
    units = {'price': 'USD'}
    version_manifest(root, 'AAA', dataset_sources={'bars_1h': {'metric_units': units}})
    catalog = AssetCatalog(tmp_path / 'cache.sqlite')
    catalog.register('root', 'version_store', root)
    catalog.refresh()
    asset = catalog.query()['assets'][0]
    assert asset['units'] == units
    assert asset['location']['path'] == str(root / 'no-payload.parquet')


def test_unknown_identifiers_are_value_errors(tmp_path):
    catalog = AssetCatalog(tmp_path / 'cache.sqlite')
    with pytest.raises(ValueError, match='Unknown catalog root: missing'):
        catalog.refresh('missing')
    with pytest.raises(ValueError, match='Unknown catalog asset: missing'):
        catalog.check_access(['missing'])


def test_corruption_is_not_offline_and_rebuild_is_atomic(tmp_path):
    root = tmp_path / 'csmar'
    root.mkdir()
    manifest = root / 'catalog.json'
    manifest.write_text(json.dumps(dict(sources=[dict(name='archive.zip', path='absent.zip',
        members=[dict(name='table.xlsx', family='prices')])])))
    catalog = AssetCatalog(tmp_path / 'cache.sqlite')
    catalog.register('csmar', 'csmar', root, asset_root=root)
    catalog.refresh()
    manifest.write_text('{')
    with pytest.raises(json.JSONDecodeError):
        catalog.rebuild()
    assert len(catalog.query()['assets']) == 1
    manifest.unlink()
    with pytest.raises(FileNotFoundError):
        catalog.refresh()
