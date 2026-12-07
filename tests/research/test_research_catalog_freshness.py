"""Catalog invalidation and query predicates retain observable source changes."""
import json
import shutil
from pathlib import Path

import pytest

from factorlab.experiments.research_catalog import Catalog, CatalogError
from tests.research.test_research_catalog import workspace, catalog


def test_changed_or_deleted_authoritative_receipt_invalidates_cached_page(workspace):
    root, make_tracker = workspace
    store = make_tracker('store')
    cat = catalog(root, store='store')
    cat.refresh()
    receipt = store.root / 'runs' / 'same.json'
    receipt.write_text('{}', encoding='utf-8')
    page = cat.results()
    assert page['records'][0]['evidence_current'] is False
    assert page['coverage'][0]['state'] == 'STALE'
    assert page['complete'] is False
    assert cat.refresh()['sources'][0]['state'] == 'CORRUPT'
    receipt.unlink()
    assert cat.refresh()['sources'][0]['state'] == 'UNAVAILABLE'
    assert len(cat.results()['records']) == 1


def test_unchanged_refresh_reuses_bounded_financial_projection(workspace, monkeypatch):
    root, make_tracker = workspace
    make_tracker('store')
    cat = catalog(root, store='store')
    cat.refresh()
    from factorlab.experiments import research_discovery
    def unexpected(_):
        pytest.fail('Unchanged receipts must not reread financial artifacts')
    monkeypatch.setattr(research_discovery, '_financial_summary', unexpected)
    assert cat.refresh()['changed'] == 0


def test_changed_report_invalidates_projection_and_refreshes_qualification(workspace):
    root, make_tracker = workspace
    store = make_tracker('store',runs=())
    directory = root/'result'
    directory.mkdir()
    report = directory/'report.json'
    report.write_text(json.dumps({'qualification':'DATA_LIMITED'}),encoding='utf-8')
    store.append_run('experiment','same',code={'commit':None,'tree':None},environment={},command=[],
                     status='SUCCEEDED',qualification='REAL_CANDIDATE',
                     validation={'financial_result_reference':'report.json','results_directory':str(directory)})
    cat = catalog(root,store='store')
    cat.refresh()
    assert len(cat.results(filters={'financial_qualification':'DATA_LIMITED'})['records']) == 1
    report.write_text(json.dumps({'qualification':'HISTORICAL_REUSE','reason':'new recorded reason'}),encoding='utf-8')
    assert cat.results()['complete'] is False
    assert cat.refresh()['changed'] == 1
    assert not cat.results(filters={'financial_qualification':'DATA_LIMITED'})['records']


def test_report_unicode_and_null_predicates(tmp_path):
    report = tmp_path/'report.json'
    report.write_text(json.dumps({'hypothesis':'资金费率收益','financial_status':'NO_INCREMENTAL_GAIN'},ensure_ascii=False),encoding='utf-8')
    cat = Catalog(tmp_path/'catalog.sqlite',create=True)
    cat.configure({'interface_version':1,'roots':[{'id':'root','path':str(tmp_path)}],
                   'sources':[{'id':'report','root':'root','path':'report.json','kind':'report'}]})
    cat.refresh()
    for filters in ({'text':'资金费率'}, {'hypothesis':'资金费率收益'},
                    {'financial_status':'NO_INCREMENTAL_GAIN'}, {'costs':None}):
        assert len(cat.results(filters=filters)['records']) == 1


@pytest.mark.parametrize('manifest', [{}, {'interface_version':1},
    {'interface_version':1,'roots':[],'sources':[{'id':'bad'}]},
    {'interface_version':1,'roots':[],'sources':[{'id':'bad','kind':'tracker','root':'absent','path':'store'}]}])
def test_invalid_registry_is_structured_input_error(tmp_path, manifest):
    cat = Catalog(tmp_path/'catalog.sqlite',create=True)
    with pytest.raises(CatalogError) as error:
        cat.configure(manifest)
    assert error.value.code == 'INVALID_REGISTRY'


def test_migration_checks_anchors_beyond_first_page_sample(workspace):
    root,make_tracker = workspace
    store = make_tracker('original',runs=tuple('run%02d'%i for i in range(20)))
    cat = catalog(root,store='original')
    cat.refresh()
    shutil.copytree(store.root,root/'moved')
    alternate = make_tracker('alternate',runs=())
    replacement = alternate.append_run('experiment','run19',code={'commit':None,'tree':None},
        environment={},command=[],status='FAILED')
    (root/'moved'/'runs'/'run19.json').write_text(json.dumps(replacement),encoding='utf-8')
    from tests.research.test_research_catalog import registry
    with pytest.raises(CatalogError) as error:
        cat.configure(registry(root,store='moved'))
    assert error.value.code == 'MIGRATION_CONFLICT'
    assert Path(cat.status()['sources'][0]['path']) == store.root


def test_comparison_bounds_are_validated_before_source_access(tmp_path,monkeypatch):
    cat = Catalog(tmp_path/'catalog.sqlite',create=True)
    def unexpected(*_):
        pytest.fail('Invalid comparison must not access sources')
    monkeypatch.setattr(cat,'_resolve',unexpected)
    for refs in ([],[{'store_id':'store','run_id':'a'}]*101):
        with pytest.raises(CatalogError) as error:
            cat.compare(refs)
        assert error.value.code == 'INVALID_REFERENCES'
