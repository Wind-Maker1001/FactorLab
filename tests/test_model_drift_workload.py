"""Model-drift input closure and Runner contracts."""
import json
import sys
import types

import pytest

from factorlab.experiments.model_drift_workloads import admission_bytes, run_model_drift, validate_inputs
from factorlab.experiments.research_tasks import validate_manifest
from factorlab.experiments.research_workloads import admission_task


@pytest.fixture
def inputs(tmp_path):
    definition = dict(schema_version=1, qualification='CONDITIONAL_SYNTHETIC',
        protocol=dict(bootstrap_paths=10), as_of='2025-01-05T00:00:00Z', feature_id='features',
        data_id='data', train_start='2024-01-01', train_end='2024-12-31',
        expected_assets=['A', 'B'], mode='controlled')
    paths = {key: tmp_path / (key + '.json') for key in ('definition', 'data')}
    paths['definition'].write_text(json.dumps(definition))
    paths['data'].write_text(json.dumps(dict(schema_version=1)))
    return paths


def task(inputs):
    return dict(id='diagnostic', entry='model_drift', parameters={},
        inputs={key: path.name for key, path in inputs.items()}, device='cpu',
        memory_budget_mb=1024, gpu_memory_limit_mb=None, timeout_seconds=60,
        outputs=['definition.json', 'study.json'])


def manifest(task):
    return dict(schema_version=1, commit='a' * 40, timeout_seconds=120, budget_cu=0, tasks=[task])


def test_registration_admission_and_cpu_contract(inputs):
    value = task(inputs)
    validate_manifest(manifest(value), inputs['data'].parent)
    normalized = admission_task(value, inputs['data'].parent)
    assert normalized['parameters']['estimated_host_bytes'] == admission_bytes(inputs)
    value['device'] = 'local_gpu'
    with pytest.raises(ValueError, match='CPU-only'):
        validate_manifest(manifest(value))
    value['device'] = 'cpu'
    value['parameters'] = {'threshold': .5}
    with pytest.raises(ValueError, match='parameters'):
        validate_manifest(manifest(value))


@pytest.mark.parametrize('field,value', [('as_of', '2025-01-05'), ('expected_assets', ['A', 'A']),
    ('train_end', '2026-01-01'), ('schema_version', True), ('mode', 'retrain'), ('feature_id', '')])
def test_invalid_definition(inputs, field, value):
    definition = json.loads(inputs['definition'].read_text())
    definition[field] = value
    inputs['definition'].write_text(json.dumps(definition))
    with pytest.raises(ValueError):
        validate_inputs(inputs)


def test_input_closure_output_closure_and_duplicate_json(inputs):
    value = task(inputs)
    value['outputs'] = ['definition.json']
    with pytest.raises(ValueError, match='study.json'):
        validate_manifest(manifest(value))
    value['outputs'].append('study.json')
    value['inputs']['extra'] = 'extra.json'
    with pytest.raises(ValueError, match='Unexpected or missing registered input'):
        validate_manifest(manifest(value))
    inputs['data'].write_text('{"schema_version":1,"schema_version":1}')
    with pytest.raises(ValueError, match='Duplicate'):
        validate_inputs(inputs)


def test_run_dispatches_lazy_study_and_preserves_qualification(inputs, tmp_path, monkeypatch):
    module = types.ModuleType('factorlab.research.model_drift.study')
    module.run_study = lambda definition, data: dict(status='DATA_LIMITED', qualification=definition['qualification'])
    monkeypatch.setitem(sys.modules, module.__name__, module)
    output = tmp_path / 'out'
    report = run_model_drift(inputs, output)
    assert report['entry'] == 'model_drift' and report['automatic_actions'] is False
    assert json.loads((output / 'study.json').read_text())['status'] == 'DATA_LIMITED'
    from factorlab.experiments.research_batch import execute_task
    execute_task(task(inputs), 'cpu', tmp_path / 'dispatch', inputs['data'].parent, 'a' * 40)
    assert (tmp_path / 'dispatch' / 'report.json').is_file()
    from factorlab.experiments.research_records import start_task
    record = start_task(task(inputs), manifest(task(inputs)), tmp_path / 'manifest.json',
                        tmp_path / 'tracked', {})
    experiment = record.tracker.get_experiment('diagnostic')['payload']
    assert experiment['walk_forward']['qualification'] == 'CONDITIONAL_SYNTHETIC'
    assert experiment['walk_forward']['automatic_actions'] is False


def test_admission_reflects_dimensions_and_parsed_source(inputs):
    before = admission_bytes(inputs)
    definition = json.loads(inputs['definition'].read_text())
    definition['protocol'].update(days=1000, assets=100, features=300)
    inputs['definition'].write_text(json.dumps(definition))
    assert admission_bytes(inputs) > before
