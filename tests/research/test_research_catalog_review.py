"""Catalog boundary regressions from independent review."""
import json
import os

import pytest

from factorlab.experiments.research_catalog import Catalog, CatalogError
from tests.research.test_research_catalog import workspace, catalog


@pytest.mark.skipif(os.name != 'nt', reason='Windows case-insensitive locator identity')
def test_nonexistent_case_alias_is_not_a_second_source(tmp_path):
    cat = Catalog(tmp_path / 'catalog.sqlite', create=True)
    manifest = {'interface_version': 1, 'roots': [{'id': 'root', 'path': str(tmp_path)}],
                'sources': [{'id': name, 'kind': 'tracker', 'root': 'root', 'path': path}
                            for name, path in [('first', 'Absent'), ('second', 'absent')]]}
    with pytest.raises(CatalogError) as error:
        cat.configure(manifest)
    assert error.value.code == 'DUPLICATE_SOURCE'


@pytest.mark.parametrize('operation', ['compare', 'reuse'])
def test_native_references_reject_extra_keys(tmp_path, operation):
    cat = Catalog(tmp_path / 'catalog.sqlite', create=True)
    refs = [dict(store_id='store', run_id='same'),
            dict(store_id='store', run_id='same', extra=True)]
    with pytest.raises(CatalogError, match='references'):
        getattr(cat, operation)(refs)


@pytest.mark.parametrize('value', [2**63, -(2**63)-1, {'nested': True}, []])
def test_scalar_filters_reject_unsupported_bindings(tmp_path, value):
    cat = Catalog(tmp_path / 'catalog.sqlite', create=True)
    with pytest.raises(CatalogError) as error:
        cat.results(filters={'status': value})
    assert error.value.code == 'INVALID_FILTER'


def test_cursor_expires_when_previous_page_receipt_changes(workspace):
    root, make_tracker = workspace
    store = make_tracker('store', runs=('a', 'b'))
    cat = catalog(root, store='store')
    cat.refresh()
    page = cat.results(limit=1)
    assert page['next_cursor']
    assert cat.results(limit=1, after=page['next_cursor'])['records']
    (store.root / 'runs' / 'a.json').write_text('{}', encoding='utf-8')
    with pytest.raises(CatalogError) as error:
        cat.results(limit=1, after=page['next_cursor'])
    assert error.value.code == 'CURSOR_EXPIRED'


def test_structured_report_fields_remain_discoverable(tmp_path):
    report = tmp_path / 'report.json'
    report.write_text(json.dumps({'qualification': {'status': 'DATA_LIMITED'},
                                  'status': ['recorded']}), encoding='utf-8')
    cat = Catalog(tmp_path / 'catalog.sqlite', create=True)
    cat.configure({'interface_version': 1, 'roots': [{'id': 'root', 'path': str(tmp_path)}],
                   'sources': [{'id': 'report', 'kind': 'report', 'root': 'root', 'path': 'report.json'}]})
    assert cat.refresh()['complete']
    assert cat.results()['records'][0]['summary']['report']['qualification'] == {'status': 'DATA_LIMITED'}
