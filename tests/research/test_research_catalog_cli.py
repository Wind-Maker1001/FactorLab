"""Catalog CLI routing and service boundary contracts."""
import json
from pathlib import Path
import sqlite3
import sys
import types
from unittest.mock import Mock

import pytest

from factorlab.experiments import research_batch, research_service


class CatalogError(ValueError):
    def __init__(self, code, message, context):
        super().__init__(message)
        self.code = code
        self.context = context


@pytest.fixture
def catalog(monkeypatch):
    instance = Mock()
    factory = Mock(return_value=instance)
    module = types.ModuleType('factorlab.experiments.research_catalog')
    module.Catalog = factory
    module.CatalogError = CatalogError
    monkeypatch.setitem(sys.modules, module.__name__, module)
    return factory, instance


def invoke(monkeypatch, capsys, *arguments):
    monkeypatch.setattr(sys, 'argv', ['factorlab-research', *arguments, '--json'])
    research_batch.main()
    return json.loads(capsys.readouterr().out)


@pytest.mark.parametrize('entry,rebuild', [('refresh', False), ('rebuild', True)])
def test_refresh_bounds(monkeypatch, capsys, catalog, entry, rebuild):
    factory, instance = catalog
    instance.refresh.return_value = {'ok': True}
    assert invoke(monkeypatch, capsys, 'research-catalog', entry, '--catalog', 'index.sqlite3',
                  '--max-records', '12', '--max-bytes', '4096') == {'ok': True}
    factory.assert_called_once_with(Path('index.sqlite3'), create=False)
    instance.refresh.assert_called_once_with(max_records=12, max_bytes=4096, rebuild=rebuild)


def test_configure_manifest(monkeypatch, capsys, catalog, tmp_path):
    factory, instance = catalog
    manifest = {'stores': [{'store_id': 'local', 'path': 'tracker'}]}
    registry = tmp_path / 'registry.json'
    registry.write_text(json.dumps(manifest), encoding='utf-8')
    instance.configure.return_value = {'ok': True}
    invoke(monkeypatch, capsys, 'research-catalog', 'configure', '--catalog', 'catalog.sqlite3',
           '--registry', str(registry))
    factory.assert_called_once_with(Path('catalog.sqlite3'), create=True)
    instance.configure.assert_called_once_with(manifest)


def test_results_filters(monkeypatch, capsys, catalog):
    _, instance = catalog
    instance.results.return_value = {'records': [], 'next_cursor': None}
    invoke(monkeypatch, capsys, 'results', '--catalog', 'catalog.sqlite3', '--model', 'ridge',
           '--status', 'SUCCEEDED', '--qualification', 'qualified', '--store-id', 'local',
           '--filter', 'seed=42', '--filter', 'dataset=prices', '--filter', 'nested={"x":true}',
           '--after', 'cursor', '--limit', '7')
    instance.results.assert_called_once_with(limit=7, after='cursor', filters={
        'model': 'ridge', 'status': 'SUCCEEDED', 'qualification': 'qualified',
        'store_id': 'local', 'seed': 42, 'dataset': 'prices', 'nested': {'x': True}})


@pytest.mark.parametrize('action', ['result', 'reproduce'])
def test_qualified_result(monkeypatch, capsys, catalog, action):
    _, instance = catalog
    getattr(instance, action).return_value = {'ok': True}
    invoke(monkeypatch, capsys, action, 'run:part', '--catalog', 'catalog.sqlite3',
           '--store-id', 'local')
    getattr(instance, action).assert_called_once_with('local', 'run:part')


@pytest.mark.parametrize('action', ['compare', 'reuse'])
def test_qualified_refs(monkeypatch, capsys, catalog, action):
    _, instance = catalog
    getattr(instance, action).return_value = {'ok': True}
    invoke(monkeypatch, capsys, action, '--catalog', 'catalog.sqlite3',
           '--run-ref', 'first:run:part', '--run-ref', 'second:run')
    getattr(instance, action).assert_called_once_with([
        {'store_id': 'first', 'run_id': 'run:part'}, {'store_id': 'second', 'run_id': 'run'}])


@pytest.mark.parametrize('arguments', [
    ['reuse', '--run-ref', 'one:run'],
    ['reuse', '--run-ref', 'one:run', '--run-ref', 'one:run'],
    ['compare', '--run-ref', 'missingseparator', '--run-ref', 'two:run'],
    ['result', 'run'],
    ['research-catalog', 'configure'],
    ['results', '--filter', 'badfilter'],
    ['results', '--tracker', 'tracker'],
])
def test_argument_errors(monkeypatch, capsys, catalog, arguments):
    with pytest.raises(SystemExit) as error:
        invoke(monkeypatch, capsys, *arguments, '--catalog', 'catalog.sqlite3')
    assert error.value.code == 2
    report = json.loads(capsys.readouterr().out)
    assert report['errors'][0]['code'] == 'CLI_ARGUMENT_ERROR'
    assert report['errors'][0]['context'] == {}


@pytest.mark.parametrize('error,code,context', [
    (CatalogError('STALE_CURSOR', 'cursor expired', {'generation': 2}), 'STALE_CURSOR', {'generation': 2}),
    (OSError('unreadable'), 'CATALOG_STORAGE_ERROR', {}),
    (sqlite3.DatabaseError('corrupt'), 'CATALOG_STORAGE_ERROR', {}),
    (ValueError('bad input'), 'CATALOG_INPUT_ERROR', {}),
])
def test_structured_errors(monkeypatch, capsys, catalog, error, code, context):
    _, instance = catalog
    instance.status.side_effect = error
    with pytest.raises(SystemExit) as exit_error:
        invoke(monkeypatch, capsys, 'research-catalog', 'status', '--catalog', 'catalog.sqlite3')
    assert exit_error.value.code == 2
    assert json.loads(capsys.readouterr().out) == {
        'interface_version': 1, 'ok': False, 'errors': [
            {'code': code, 'path': '/catalog', 'message': str(error), 'context': context}]}


def test_unexpected_errors_propagate(monkeypatch, capsys, catalog):
    _, instance = catalog
    instance.status.side_effect = RuntimeError('programming bug')
    with pytest.raises(RuntimeError, match='programming bug'):
        invoke(monkeypatch, capsys, 'research-catalog', 'status', '--catalog', 'catalog.sqlite3')


def test_existing_tracker_routing(monkeypatch, capsys, tmp_path):
    (tmp_path / 'index.sqlite3').touch()
    method = Mock(return_value={'records': []})
    monkeypatch.setattr(research_service, 'results', method)
    invoke(monkeypatch, capsys, 'results', '--tracker', str(tmp_path), '--model', 'ridge')
    method.assert_called_once_with(tmp_path, limit=50, after=None, model='ridge',
                                   status=None, qualification=None)
