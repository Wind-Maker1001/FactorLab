import json
from copy import deepcopy

import pytest

from factorlab.experiments import research_tasks as tasks
from factorlab.experiments.research_contracts import ManifestError
from factorlab.experiments.research_discovery import capabilities, describe, validate_report


def test_decision_histories_and_scalar_inference_projection(tmp_path):
    from factorlab.experiments.research_records import _write_financial_summary
    from factorlab.experiments.lifecycle import artifact_receipt

    decisions = [dict(at=f'2025-01-01T{i:04d}', weights={'a@1': .5, 'b@1': .5},
                      turnover=.02, cost=.001, constraint_checks={'sum': True},
                      risk_budget_deviation=.01, input_identity='a' * 64)
                 for i in range(1000)]
    inference = dict(observations=1000, p_value=.03, interval95=[-.1, .2],
                     effect_size=.05, diagnostics={'observations': 999},
                     limitations=['Retrospective only'])
    value = dict(observations=1000, decisions=1000,
                 methods={'equal': dict(decisions=decisions),
                          'replay': dict(decisions=1000)}, inference=inference,
                 summary={'observations': [{'at': 'detail'}]})
    originals = {}
    artifacts = {}
    for name in ('report.json', 'study.json'):
        path = tmp_path / name
        path.write_text(json.dumps(value), encoding='utf-8')
        originals[name] = path.read_bytes()
        artifacts[name] = artifact_receipt(path)
    assert sum(map(len, originals.values())) > 262144
    receipts = deepcopy(artifacts)
    compact = _write_financial_summary(tmp_path, artifacts, 'cross_strategy')
    assert compact.stat().st_size < 262144
    projections = json.loads(compact.read_text())['projections']
    for name, projected in projections.items():
        assert projected['observations'] == projected['decisions'] == 1000
        assert projected['methods']['equal'] == {}
        assert projected['methods']['replay']['decisions'] == 1000
        assert projected['inference'] == inference
        assert projected['summary'] == {}
        assert (tmp_path / name).read_bytes() == originals[name]
        assert artifact_receipt(tmp_path / name) == receipts[name]
    assert artifacts == receipts


def test_large_detail_has_verified_scalar_summary(tmp_path):
    from factorlab.experiments.research_records import _write_financial_summary
    from factorlab.experiments.research_discovery import _financial_summary
    from factorlab.experiments.lifecycle import artifact_receipt

    report = tmp_path / 'report.json'
    report.write_text(json.dumps(dict(status='COMPLETED', metrics={'net_return': .1},
                                     observations=['x' * 300000])), encoding='utf-8')
    study = tmp_path / 'study.json'
    study.write_text(json.dumps(dict(qualification='CONTROLLED', methods={
        'equal': dict(status='COMPLETED', metrics={'sharpe': 1.}, daily=['x' * 300000])})),
        encoding='utf-8')
    artifacts = {path.name: artifact_receipt(path) for path in (report, study)}
    compact = _write_financial_summary(tmp_path, artifacts)
    artifacts[compact.name] = artifact_receipt(compact)
    run = dict(artifacts=artifacts, validation=dict(results_directory=str(tmp_path),
        financial_result_reference='report.json', financial_summary_reference=compact.name))
    result = _financial_summary(run)
    assert result['status'] == 'VERIFIED_SUMMARY'
    assert result['detail_verification'] == 'NOT_VERIFIED'
    assert result['summary']['metrics'] == {'net_return': .1}
    assert result['study']['summary']['methods']['equal'] == dict(
        status='COMPLETED', metrics={'sharpe': 1.})
    assert _financial_summary(run, max_bytes=10)['status'] == 'EXCEEDS_SUMMARY_BYTE_LIMIT'
    artifacts['report.json'] = dict(artifacts['report.json'], sha256='a' * 64)
    with pytest.raises(ValueError, match='detail receipt identity'):
        _financial_summary(run)
    artifacts['report.json'] = artifact_receipt(report)
    compact.write_bytes(compact.read_bytes() + b' ')
    with pytest.raises(ValueError, match='checksum'):
        _financial_summary(run)


@pytest.mark.parametrize('entry,study,expected', [
    ('model_drift', dict(qualification='DATA_LIMITED', automatic_actions=False,
        study=dict(state={'status': 'WARNING'}, drift=dict(overall={'feature': {
            'psi': .2, 'quantiles': [0., .5, 1.]}}, universe={'daily_coverage': [{'date': '2026-01-01'}]}),
            prediction_quality={'model': {'metrics': {'rank_ic': .1}, 'daily': [1, 2]}},
            limitations=['Not prospective evidence'])),
        {'study', 'qualification', 'automatic_actions'}),
    ('strategy_package_replay', dict(qualification='SYNTHETIC', final_nav=1.2,
        sessions=100, trades=12, evidence=['NO LIVE MONEY', 'FORMAL_ADMISSION_BLOCKED'],
        execution_scope={'market': 'us_equity'}, limitations=['Research only']),
        {'final_nav', 'sessions', 'trades', 'evidence', 'execution_scope', 'limitations'}),
    ('cross_strategy', dict(qualification='CONTROLLED', inference={'comparisons': {
        'equal': {'confidence_interval': [-.1, .3], 'p_value': .2}}},
        methods={'equal': {'daily': ['detail'], 'metrics': {'return': .1}}}),
        {'inference', 'methods', 'qualification'}),
])

def test_entry_aggregate_projection_retains_evidence(tmp_path, entry, study, expected):
    from factorlab.experiments.research_records import _write_financial_summary
    from factorlab.experiments.lifecycle import artifact_receipt

    report = tmp_path / 'report.json'
    report.write_text(json.dumps({'entry': entry}), encoding='utf-8')
    path = tmp_path / 'study.json'
    path.write_text(json.dumps(study), encoding='utf-8')
    artifacts = {p.name: artifact_receipt(p) for p in (report, path)}
    compact = _write_financial_summary(tmp_path, artifacts, entry)
    projection = json.loads(compact.read_bytes())['projections']['study.json']
    assert expected <= projection.keys()
    if entry == 'model_drift':
        assert projection['study']['drift']['overall']['feature']['quantiles'] == [0., .5, 1.]
        assert 'daily_coverage' not in projection['study']['drift']['universe']
        assert projection['study']['prediction_quality']['model'] == {'metrics': {'rank_ic': .1}}
    elif entry == 'cross_strategy':
        assert projection['inference'] == study['inference']
        assert 'daily' not in projection['methods']['equal']
    else:
        assert projection == study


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
