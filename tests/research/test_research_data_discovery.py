import csv
from copy import deepcopy
import hashlib
import json

import pytest

from factorlab.experiments.research_data_discovery import (
    hub_capabilities, inventory_assets, match_asset, match_assets, version_assets,
)


@pytest.fixture
def asset():
    return dict(asset_id='BTC/funding/2026-01', source='BINANCE', data_type='funding',
                market='USDM', symbols=['BTC'], fields=['funding_time', 'rate'],
                start='2026-01-01T00:00:00Z', end='2026-01-31T23:00:00Z',
                version='v1', qualification={'historical_pit': True}, gaps=[], license='PUBLIC')


@pytest.mark.parametrize('requirement,change,state', [
    ({'source': 'BINANCE', 'fields': ['rate']}, {}, 'EXACT_MATCH'),
    ({'symbols': ['BTC', 'ETH']}, {}, 'PARTIAL_MATCH'),
    ({'historical_pit': True}, {'qualification': {'pit_status': 'CONDITIONAL_UNIVERSE'}},
     'HISTORICAL_QUALIFICATION_INSUFFICIENT'),
    ({'fields': ['price']}, {}, 'MISSING_FIELDS'),
    ({'version': 'v2'}, {}, 'VERSION_INCOMPATIBLE'),
    ({'source': 'OTHER'}, {}, 'NO_MATCH'),
    ({'fields': ['rate']}, {'fields': None}, 'UNCONFIRMED'),
])
def test_match_categories(asset, requirement, change, state):
    assert match_asset(asset | change, requirement)['state'] == state


def test_catalog_aggregate_does_not_impersonate_partition(asset):
    from factorlab.experiments.research_data_discovery import match_catalog
    first = asset | dict(dataset_id='funding', location={'path': 'first'})
    second = first | dict(asset_id='ETH/funding/2026-01', symbols=['ETH'],
                          location={'path': 'second'})
    candidate = match_catalog([first, second], {})['candidates'][0]
    assert candidate['asset_id'] is None
    assert candidate['asset']['asset_id'] is None
    assert candidate['asset']['location'] is None
    assert candidate['asset_ids'] == [first['asset_id'], second['asset_id']]
    assert [b['location'] for b in candidate['bindings']] == [{'path': 'first'}, {'path': 'second'}]


def test_all_obstructions_survive(asset):
    result = match_asset(asset | {'qualification': {}},
                         {'historical_pit': True, 'fields': ['price'], 'version': 'v2'})
    assert {d['state'] for d in result['diagnostics']} == {
        'HISTORICAL_QUALIFICATION_INSUFFICIENT', 'MISSING_FIELDS', 'VERSION_INCOMPATIBLE'}
    assert match_assets([], {'source': 'BINANCE'})['state'] == 'NO_MATCH'
    assert match_assets([asset], {})['automatic_selection'] is False


def test_coverage_and_unknown_gaps(asset):
    assert match_asset(asset, {'start': '2025-01-01'})['state'] == 'PARTIAL_MATCH'
    assert match_asset(asset, {'end': '2027-01-01'})['state'] == 'PARTIAL_MATCH'
    assert match_asset(asset | {'gaps': None}, {'start': '2026-01-02'})['state'] == 'UNCONFIRMED'
    assert match_asset(asset | {'gaps': ['2026-01-02']}, {'start': '2026-01-01'})['state'] == 'PARTIAL_MATCH'


def test_inventory_streaming_filter_and_paging(tmp_path):
    path = tmp_path / 'inventory.csv'
    fields = ['source', 'asset', 'table', 'member', 'fields', 'date_min', 'date_max']
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for i in range(10):
            writer.writerow(dict(source='CSMAR', asset=str(i), table='prices', fields='claim'))
    page = inventory_assets(path, source='CSMAR', limit=2)
    assert len(page['assets']) == 2 and page['next_offset'] == 2
    assert page['assets'][0]['fields'] is None
    assert page['assets'][0]['license'] is None
    assert page['assets'][0]['license_reference'] is None
    assert inventory_assets(path, source='missing')['assets'] == []
    assert inventory_assets(path, limit=2, offset=8)['next_offset'] is None
    with pytest.raises(ValueError):
        inventory_assets(path, limit=0)


@pytest.mark.parametrize('content', [
    'asset,table\na,returns\n',
    'asset,source,table,fields\na,test,returns\n',
    'asset,source,table\na\n',
    'asset,source,table\na,test,returns,extra\n',
    'asset,source,table\na,,returns\n',
])
def test_malformed_inventory_is_an_input_error(tmp_path, content):
    path = tmp_path / 'inventory.csv'
    path.write_text(content)
    with pytest.raises(ValueError, match='Inventory'):
        inventory_assets(path)


def test_verified_version_metadata_does_not_open_objects(tmp_path):
    payload = dict(schema_version=1, source_identity=dict(provider='BINANCE',
                   knowledge_time='ACQUISITION_ONLY', pit_status='CONDITIONAL_UNIVERSE'),
                   symbols={'BTC': {}}, partitions={'BTC/funding/2026-01': dict(
                       path='objects/absent.parquet', first='2026-01-01', last='2026-01-31',
                       rows=30, gaps=[], coverage='OBSERVED_EVENTS_ONLY')})
    version = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(',', ':'),
                                        default=str).encode()).hexdigest()
    (tmp_path / 'versions').mkdir()
    (tmp_path / 'LATEST').write_text(version)
    marker = tmp_path / 'versions' / (version + '.json')
    marker.write_text(json.dumps(payload | {'version_id': version}))
    page = version_assets(tmp_path)
    item = page['assets'][0]
    assert item['version'] == version and item['fields'] is None
    assert item['accessibility'] == 'NOT_CHECKED'
    assert item['qualification']['historical_pit'] is None
    assert not (tmp_path / 'objects').exists()
    payload['source_identity']['provider'] = 'OTHER'
    marker.write_text(json.dumps(payload | {'version_id': version}))
    with pytest.raises(ValueError, match='identity mismatch'):
        version_assets(tmp_path)


@pytest.mark.parametrize('requirement', [
    {'fields': 'rate'}, {'symbols': 1}, {'market': ''}, {'source': False},
    {'start': '2026-01-01T01:00:00'}, {'start': '2027-01-01', 'end': '2026-01-01'},
])
def test_invalid_requirements_rejected_even_when_metadata_unknown(asset, requirement):
    with pytest.raises(ValueError):
        match_asset(asset | {'fields': None, 'symbols': None}, requirement)
    with pytest.raises(ValueError):
        match_assets([], requirement)


def test_gaps_outside_requested_window_and_match_scope(asset):
    result = match_asset(asset | {'gaps': ['2026-01-01']},
                         {'start': '2026-01-02', 'end': '2026-01-03'})
    assert result['state'] == 'EXACT_MATCH'
    assert result['usable'] is None
    assert result['match_scope'] == 'DECLARED_METADATA_COMPATIBILITY_ONLY'


def test_known_inventory_schema_projection(tmp_path):
    path = tmp_path / 'inventory.csv'
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=['source', 'asset', 'table', 'fields'])
        writer.writeheader()
        writer.writerow(dict(source='CSMAR', asset='a', table='t',
                             fields=json.dumps({'sheet1': {'headers': ['date', 'rate']}})))
    assert inventory_assets(path)['assets'][0]['fields'] == ['date', 'rate']


def test_hub_support_does_not_claim_assets():
    class Hub:
        def capabilities(self):
            return {'local': frozenset({'prices', 'calendar'})}
    assert hub_capabilities(Hub()) == dict(interface_version=1,
        sources={'local': ['calendar', 'prices']}, evidence='ADAPTER_CAPABILITIES_ONLY')


@pytest.mark.parametrize('source', ['CSMAR', 'OTHER'])
def test_inventory_license_is_declared_per_asset_not_inferred_from_source(tmp_path, source):
    path = tmp_path / 'inventory.csv'
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=['source', 'asset', 'table', 'license', 'license_reference'])
        writer.writeheader()
        writer.writerow(dict(source=source, asset='declared', table='prices',
                             license='RESTRICTED_BY_OWNER', license_reference='owner-contract'))
        writer.writerow(dict(source=source, asset='unknown', table='prices'))
        writer.writerow(dict(source='ISOLATED', asset='separate', table='prices',
                             license='SEPARATE_TERMS', license_reference='other-contract'))
    declared, unknown = inventory_assets(path, source=source)['assets']
    assert (declared['license'], declared['license_reference']) == ('RESTRICTED_BY_OWNER', 'owner-contract')
    assert unknown['license'] is None and unknown['license_reference'] is None
    isolated = inventory_assets(path, source='ISOLATED')['assets'][0]
    assert (isolated['license'], isolated['license_reference']) == ('SEPARATE_TERMS', 'other-contract')
