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


def test_resource_binding_shared_by_admission_and_execution(installed, monkeypatch, tmp_path):
    from dataclasses import replace
    from factorlab.experiments.research_workloads import execution_parameters
    executed = []

    def execute(parameters, inputs, output, commit):
        executed.append(dict(parameters))
        return installed.execute(parameters, inputs, output, commit)

    bound = replace(installed, execute=execute,
        bind_resources=lambda parameters, task: dict(
            parameters, memory_limit=task['memory_budget_mb'], deadline=task['timeout_seconds']))
    entry = SimpleNamespace(load=lambda: lambda: {'synthetic_scale': bound})
    monkeypatch.setattr(workload_registry.metadata, 'entry_points', lambda **_: [entry])
    (tmp_path / 'input.json').write_text('{"value": 7}')
    task = manifest()['tasks'][0]
    parameters = execution_parameters(task)
    assert parameters == dict(count=2, memory_limit=64, deadline=30)
    assert admission_task(task, tmp_path)['parameters'] == dict(parameters, estimated_host_bytes=32 * 1024**2)
    execute_task(task, 'cpu', tmp_path, tmp_path, 'a' * 40)
    assert executed == [parameters]
    assert json.loads((tmp_path / 'report.json').read_text())['value'] == 14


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


def test_registry_scope_is_lazy_nested_and_fresh(installed, monkeypatch):
    calls = []
    entry = SimpleNamespace(load=lambda: lambda: calls.append(1) or {'synthetic_scale': installed})
    monkeypatch.setattr(workload_registry.metadata, 'entry_points', lambda **_: [entry])
    with workload_registry.workload_scope():
        assert calls == []
    with workload_registry.workload_scope():
        first = workload_registry.installed_workloads()
        with workload_registry.workload_scope():
            assert workload_registry.installed_workloads() is first
            assert workload_registry.workload_provider('synthetic_scale') is entry
        with pytest.raises(TypeError):
            first['other'] = installed
    assert len(calls) == 1
    assert workload_registry.installed_workloads() is not first
    assert workload_registry.installed_workloads() is not first
    assert len(calls) == 3


def test_registry_scope_resets_after_failure(installed, monkeypatch):
    calls = []
    entry = SimpleNamespace(load=lambda: lambda: calls.append(1) or {'synthetic_scale': installed})
    monkeypatch.setattr(workload_registry.metadata, 'entry_points', lambda **_: [entry])
    with pytest.raises(RuntimeError):
        with workload_registry.workload_scope():
            workload_registry.installed_workloads()
            raise RuntimeError('failed operation')
    with workload_registry.workload_scope():
        workload_registry.installed_workloads()
    assert len(calls) == 2


def test_public_operations_load_provider_once(installed, monkeypatch, tmp_path):
    from factorlab.experiments.research_discovery import capabilities
    calls = []
    entry = SimpleNamespace(load=lambda: lambda: calls.append(1) or {'synthetic_scale': installed})
    monkeypatch.setattr(workload_registry.metadata, 'entry_points', lambda **_: [entry])
    (tmp_path / 'input.json').write_text('{"value": 7}')
    for operation in (lambda: validate_manifest(manifest(), tmp_path),
                      capabilities,
                      lambda: admission_task(manifest()['tasks'][0], tmp_path),
                      lambda: execute_task(manifest()['tasks'][0], 'cpu', tmp_path, tmp_path, 'a' * 40)):
        before = len(calls)
        operation()
        assert len(calls) == before + 1


def test_provider_identity_uses_validated_snapshot(installed, monkeypatch):
    from factorlab.experiments.research_recovery import workload_identity
    calls = []
    distribution = SimpleNamespace(metadata={'Name': 'synthetic-provider'}, version='1.0',
                                   read_text=lambda name: {'RECORD': 'record', 'direct_url.json': 'url'}[name])
    entry = SimpleNamespace(name='synthetic', value='synthetic:factory', dist=distribution,
                            load=lambda: lambda: calls.append(1) or {'synthetic_scale': installed})
    monkeypatch.setattr(workload_registry.metadata, 'entry_points', lambda **_: [entry])
    assert workload_identity('synthetic_scale') == dict(
        entry_point=dict(name='synthetic', value='synthetic:factory'),
        distribution=dict(name='synthetic-provider', version='1.0', record='record', direct_url='url'),
        requirements={})
    assert len(calls) == 1


def test_public_workload_cannot_be_shadowed(installed, monkeypatch):
    entry = SimpleNamespace(load=lambda: lambda: {'gbm': installed})
    monkeypatch.setattr(workload_registry.metadata, 'entry_points', lambda **_: [entry])
    with pytest.raises(ValueError, match='shadows a public entry'):
        workload_registry.installed_workloads()


def test_ambiguous_provider_rejected(installed, monkeypatch):
    entry = SimpleNamespace(load=lambda: lambda: {'synthetic_scale': installed})
    monkeypatch.setattr(workload_registry.metadata, 'entry_points', lambda **_: [entry, entry])
    with pytest.raises(ValueError, match='Duplicate installed workload'):
        workload_registry.installed_workloads()
