import json
from copy import deepcopy

import pytest

from factorlab.experiments import research_tasks as tasks
from factorlab.experiments.research_contracts import ManifestError
from factorlab.experiments.research_discovery import capabilities, describe, validate_report


def manifest(entry='gbm'):
    return dict(schema_version=1, commit='a' * 40, timeout_seconds=600, budget_cu=0,
                tasks=[deepcopy(describe(entry)['minimal_configuration']['task'])])


def test_every_registered_entry_has_structurally_valid_example():
    report = capabilities()
    assert [item['entry'] for item in report['entries']] == list(tasks.ENTRIES)
    for item in report['entries']:
        tasks.validate_manifest(manifest(item['entry']))
    assert describe('model_drift')['inputs']['data']['formats'] == ['.json']


def test_new_registered_entry_is_not_hidden(monkeypatch):
    monkeypatch.setattr(tasks, 'ENTRIES', tasks.ENTRIES + ('future',))
    monkeypatch.setitem(tasks.PARAMETERS, 'future', set())
    assert capabilities()['entries'][-1]['entry'] == 'future'
    assert describe('future')['metadata_status'] == 'NOT_DECLARED'


@pytest.mark.parametrize('change,path', [
    (lambda m: m['tasks'][0]['parameters'].update(seed=-1), '/tasks/0/parameters/seed'),
    (lambda m: m['tasks'][0]['parameters'].update(unknown=1), '/tasks/0/parameters/unknown'),
    (lambda m: m['tasks'][0].update(memory_budget_mb=0), '/tasks/0/memory_budget_mb'),
    (lambda m: m.update(commit='wrong'), '/commit'),
])
def test_field_diagnostics(change, path):
    value = manifest()
    change(value)
    with pytest.raises(ManifestError) as caught:
        tasks.validate_manifest(value)
    assert caught.value.to_dict()['path'] == path


def test_missing_named_input_and_file_are_actionable(tmp_path):
    value = manifest('cross_strategy')
    del value['tasks'][0]['inputs']['data']
    path = tmp_path / 'manifest.json'
    path.write_text(json.dumps(value))
    report = validate_report(path)
    assert not report['valid']
    issue = report['diagnostics'][0]
    assert issue['path'] == '/tasks/0/inputs/data'
    assert issue['context']['missing'] == ['data']
    value = manifest('cross_strategy')
    path.write_text(json.dumps(value))
    assert validate_report(path)['diagnostics'][0]['path'] == '/tasks/0/inputs/definition'


def test_normal_manifest_and_invalid_json(tmp_path):
    path = tmp_path / 'manifest.json'
    path.write_text(json.dumps(manifest()))
    assert validate_report(path)['valid']
    path.write_text('{')
    assert validate_report(path)['diagnostics'][0]['code'] == 'INVALID_JSON'
