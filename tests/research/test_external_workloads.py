"""Installed workload definitions share validation, admission and execution."""
import json
from types import SimpleNamespace

import pytest

from factorlab.experiments import workload_registry
from factorlab.experiments.research_tasks import validate_manifest
from factorlab.experiments.research_workloads import admission_task
from factorlab.experiments.research_selection import ResourceRefusal, select_task
from factorlab.experiments.research_batch import execute_task


@pytest.fixture
def installed(monkeypatch):
    def validate(parameters):
        if type(parameters['count']) is not int or parameters['count'] <= 0:
            raise ValueError('count must be a positive integer')

    def execute(parameters, inputs, output, commit):
        result = dict(value=json.loads(inputs['data'].read_text())['value'] * parameters['count'])
        (output / 'report.json').write_text(json.dumps(result))
        return result

    workload = workload_registry.Workload(
        parameters=frozenset({'count'}), defaults={'count': 2}, validate_parameters=validate,
        input_contract=lambda _: dict(required=['data'], allowed=['data']),
        validate_inputs=lambda inputs: json.loads(inputs['data'].read_text()),
        admit=lambda parameters, _: dict(parameters, estimated_host_bytes=32 * 1024**2),
        execute=execute, requirements=())
    entry = SimpleNamespace(load=lambda: lambda: {'synthetic_scale': workload})
    monkeypatch.setattr(workload_registry.metadata, 'entry_points', lambda **_: [entry])
    return workload


def manifest():
    return dict(schema_version=1, commit='a' * 40, timeout_seconds=60, budget_cu=0,
                tasks=[dict(id='scale', entry='synthetic_scale', parameters={},
                            inputs={'data': 'input.json'}, device='auto', memory_budget_mb=64,
                            gpu_memory_limit_mb=None, timeout_seconds=30, outputs=['report.json'])])


def test_external_validation_admission_and_execution(installed, tmp_path):
    (tmp_path / 'input.json').write_text('{"value": 7}')
    submission = validate_manifest(manifest(), tmp_path)
    task = submission['tasks'][0]
    admitted = admission_task(task, tmp_path)
    assert admitted['parameters']['count'] == 2
    selected = select_task(admitted, dict(host_available_bytes=1024**3, gpus=[]))
    assert selected['device'] == 'cpu'
    execute_task(task, 'cpu', tmp_path, tmp_path, submission['commit'])
    assert json.loads((tmp_path / 'report.json').read_text())['value'] == 14
    task['memory_budget_mb'] = 1
    with pytest.raises(ResourceRefusal):
        select_task(admission_task(task, tmp_path), dict(host_available_bytes=1024**3, gpus=[]))


def test_external_invalid_parameters_and_bindings(installed, tmp_path):
    value = manifest()
    value['tasks'][0]['parameters'] = {'count': -1}
    with pytest.raises(ValueError, match='positive integer'):
        validate_manifest(value)
    value['tasks'][0]['parameters'] = {'unregistered': 1}
    with pytest.raises(ValueError, match='Unregistered research parameters'):
        validate_manifest(value)
    value['tasks'][0]['parameters'] = {}
    value['tasks'][0]['inputs'] = {}
    with pytest.raises(ValueError, match='missing registered input'):
        validate_manifest(value)


def test_public_workload_cannot_be_shadowed(installed, monkeypatch):
    entry = SimpleNamespace(load=lambda: lambda: {'benchmark': installed})
    monkeypatch.setattr(workload_registry.metadata, 'entry_points', lambda **_: [entry])
    with pytest.raises(ValueError, match='shadows a public entry'):
        workload_registry.installed_workloads()


def test_ambiguous_provider_rejected(installed, monkeypatch):
    entry = SimpleNamespace(load=lambda: lambda: {'synthetic_scale': installed})
    monkeypatch.setattr(workload_registry.metadata, 'entry_points', lambda **_: [entry, entry])
    with pytest.raises(ValueError, match='Duplicate installed workload'):
        workload_registry.installed_workloads()
