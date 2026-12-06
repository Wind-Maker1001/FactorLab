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


def test_strategy_package_discovery_uses_formal_contract():
    contract = describe('strategy_package_replay')
    assert contract['metadata_status'] == 'DECLARED'
    assert contract['required_outputs'] == ['definition.json', 'study.json']
    assert contract['devices'] == ['cpu', 'auto']
    assert len(contract['conditional_input_contracts']) == 2
    value = manifest('strategy_package_replay')
    tasks.validate_manifest(value)
    value['tasks'][0]['inputs'].update(prediction_definition='pd.json', prediction_receipt_r1='r1.json')
    tasks.validate_manifest(value)
    del value['tasks'][0]['inputs']['prediction_definition']
    with pytest.raises(ManifestError) as caught:
        tasks.validate_manifest(value)
    assert caught.value.to_dict()['path'] == '/tasks/0/inputs/prediction_definition'
    usdm = manifest('strategy_package_replay')
    usdm['tasks'][0]['inputs'] = dict(definition='definition.json', events='events.json')
    tasks.validate_manifest(usdm)


def test_econometrics_discovery_uses_formal_contract():
    contract = describe('financial_econometrics')
    assert contract['metadata_status'] == 'DECLARED'
    assert contract['inputs']['data']['formats'] == ['.csv', '.parquet']
    assert contract['required_outputs'] == ['definition.json', 'study.json']
    value = manifest('financial_econometrics')
    value['tasks'][0]['inputs'].update(events='events.csv', calendar='calendar.csv', audit='audit.parquet')
    tasks.validate_manifest(value)
    del value['tasks'][0]['inputs']['data']
    with pytest.raises(ManifestError) as caught:
        tasks.validate_manifest(value)
    assert caught.value.to_dict()['path'] == '/tasks/0/inputs/data'


def test_capabilities_call_cold_does_not_import_numeric_environment():
    import os
    from pathlib import Path
    import subprocess
    import sys

    environment = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[2] / 'src'))
    result = subprocess.run([sys.executable, '-c',
        "import sys; from factorlab.experiments.research_discovery import capabilities; "
        "capabilities(); assert not ({'numpy','pandas','scipy'} & sys.modules.keys())"],
        env=environment, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize('entry,suffixes', [
    ('grid_scan', ['.npy']), ('strategy_replay', ['.npz']), ('tier2_mc', ['.npz']),
    ('stationary_bootstrap', ['.npz']), ('permutation_replay', ['.npz']),
    ('overfitting', ['.csv', '.parquet']), ('model_lifecycle', ['.parquet']),
    ('parameter_robustness', ['.json']), ('cross_strategy', ['.json']),
])
def test_actual_data_formats_and_example_suffixes(entry, suffixes):
    contract = describe(entry)
    assert contract['inputs']['data']['formats'] == suffixes
    assert contract['minimal_configuration']['task']['inputs']['data'].endswith(suffixes[0])
    assert contract['supported_upload_formats'] != suffixes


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


def test_financial_wrapper_projects_bounded_study_and_preserves_negative_results(tmp_path):
    from factorlab.experiments.research_discovery import _financial_summary

    (tmp_path / 'report.json').write_text(json.dumps({'entry': 'model_drift'}))
    (tmp_path / 'study.json').write_text(json.dumps({
        'qualification': 'DATA_LIMITED', 'study': {'net_return': -0.2}, 'account_traces': [1, 2]}))
    run = {'validation': {'financial_result_reference': 'report.json',
                           'results_directory': str(tmp_path), 'research_entry': 'model_drift'}}
    report = _financial_summary(run)
    assert report['study']['summary']['study']['net_return'] == -0.2
    assert report['study']['summary']['qualification'] == 'DATA_LIMITED'
    assert 'account_traces' not in report['study']['summary']
    (tmp_path / 'study.json').write_bytes(b'x' * 262145)
    assert _financial_summary(run)['study']['status'] == 'EXCEEDS_SUMMARY_BYTE_LIMIT'


def test_normal_manifest_and_invalid_json(tmp_path):
    path = tmp_path / 'manifest.json'
    path.write_text(json.dumps(manifest()))
    assert validate_report(path)['valid']
    path.write_text('{')
    assert validate_report(path)['diagnostics'][0]['code'] == 'INVALID_JSON'
