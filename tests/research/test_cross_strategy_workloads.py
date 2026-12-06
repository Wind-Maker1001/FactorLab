"""Portable runner contracts, independent of optional allocation solvers."""
import json
import sys
import types

import pandas as pd
import pytest

from factorlab.experiments.cross_strategy_workloads import admission_bytes, run_cross_strategy, validate_inputs
from factorlab.experiments.research_tasks import CPU_ENTRIES, PARAMETERS, RESEARCH_ENTRIES, validate_manifest
from factorlab.experiments.research_workloads import admission_task


@pytest.fixture
def inputs(tmp_path):
    definition = dict(schema_version=1, qualification='CONDITIONAL_SYNTHETIC',
                      timestamp_semantics='INTERVAL_START',
                      protocol=dict(methods=['equal', 'minimum_variance'], bootstrap_paths=10))
    metadata = dict(account_id='account', currency='USD', calendar='NYSE',
                    return_period='daily', evidence_status='SYNTHETIC')
    data = dict(schema_version=1,
                strategies=[dict(metadata, strategy_id='a', version='1'),
                            dict(metadata, strategy_id='b', version='2')],
                observations=[{'timestamp': '2025-01-01T00:00:00Z',
                               'available_at': '2025-01-02T00:00:00Z', 'a@1': .01, 'b@2': None},
                              {'timestamp': '2025-01-02T00:00:00Z',
                               'available_at': '2025-01-03T00:00:00Z', 'a@1': -.01, 'b@2': .02}])
    paths = {name: tmp_path / (name + '.json') for name in ('definition', 'data')}
    for name, value in [('definition', definition), ('data', data)]:
        paths[name].write_text(json.dumps(value), encoding='utf-8')
    return paths


def change(inputs, name, mutate):
    value = json.loads(inputs[name].read_text())
    mutate(value)
    inputs[name].write_text(json.dumps(value), encoding='utf-8')


def task(inputs):
    return dict(id='allocation', entry='cross_strategy', parameters={},
                inputs={key: path.name for key, path in inputs.items()}, device='cpu',
                memory_budget_mb=1024, gpu_memory_limit_mb=None, timeout_seconds=60,
                outputs=['definition.json', 'study.json'])


def manifest(task):
    return dict(schema_version=1, commit='a' * 40, timeout_seconds=120, budget_cu=0, tasks=[task])


def test_registered_cpu_empty_parameters_and_named_closure(inputs):
    assert 'cross_strategy' in RESEARCH_ENTRIES and 'cross_strategy' in CPU_ENTRIES
    assert PARAMETERS['cross_strategy'] == set()
    value = task(inputs)
    validate_manifest(manifest(value), inputs['data'].parent)
    normalized = admission_task(value, inputs['data'].parent)
    assert normalized['parameters']['estimated_host_bytes'] == admission_bytes(inputs)
    value['parameters'] = {'paths': 10}
    with pytest.raises(ValueError, match='parameters'):
        validate_manifest(manifest(value))
    value['parameters'] = {}
    value['device'] = 'local_gpu'
    with pytest.raises(ValueError, match='CPU-only'):
        validate_manifest(manifest(value))
    value['device'] = 'cpu'
    value['inputs']['extra'] = 'data.json'
    with pytest.raises(ValueError, match='exactly'):
        validate_manifest(manifest(value))


def test_null_is_preserved_and_memory_scales_with_bootstrap(inputs):
    _, _, returns, releases = validate_inputs(inputs)
    assert pd.isna(returns.loc[returns.index[0], 'b@2'])
    assert list(returns.columns) == ['a@1', 'b@2']
    assert releases.iloc[0] > returns.index[0]
    before = admission_bytes(inputs)
    change(inputs, 'definition', lambda d: d['protocol'].update(bootstrap_paths=100))
    assert admission_bytes(inputs) > before


@pytest.mark.parametrize('mutation', [
    lambda d: d['strategies'][1].update(currency='USDT'),
    lambda d: d['strategies'][1].update(calendar='24/7'),
    lambda d: d['strategies'][1].update(return_period='hourly'),
    lambda d: d['strategies'][1].update(strategy_id='a', version='1'),
    lambda d: d['observations'][0].pop('b@2'),
    lambda d: d['observations'][0].update(unknown=.1),
    lambda d: d['observations'][0].update(available_at='2024-01-01T00:00:00Z'),
    lambda d: d['observations'][0].update(timestamp='2025-01-01'),
    lambda d: d['observations'][0].update({'a@1': True}),
    lambda d: d['observations'][0].update({'a@1': float('inf')}),
    lambda d: d['observations'].reverse(),
])
def test_rejects_incompatible_or_ambiguous_actual_inputs(inputs, mutation):
    change(inputs, 'data', mutation)
    with pytest.raises(ValueError):
        validate_inputs(inputs)


@pytest.mark.parametrize('mutation', [
    lambda d: d.update(timestamp_semantics='INTERVAL_END'),
    lambda d: d.update(qualification='REAL_CANDIDATE'),
    lambda d: d['protocol'].update(qualification='OTHER'),
    lambda d: d['protocol'].update(paths=10),
    lambda d: d['protocol'].update(bootstrap_paths=True),
    lambda d: d['protocol'].update(methods=['equal', 'equal']),
])
def test_rejects_invalid_definition(inputs, mutation):
    change(inputs, 'definition', mutation)
    with pytest.raises(ValueError):
        validate_inputs(inputs)


def test_runner_preserves_missing_outcomes_with_lazy_study_stub(inputs, tmp_path, monkeypatch):
    module = types.ModuleType('factorlab.research.cross_strategy.study')
    class Protocol:
        def __init__(self, **values):
            self.__dict__.update(values)
    def replay(returns, available_at, protocol):
        assert pd.isna(returns.iloc[0, 1])
        assert protocol.methods == ('equal', 'minimum_variance')
        assert protocol.qualification == 'CONDITIONAL_SYNTHETIC'
        return dict(estimand='FIXED_RETURN_REPLAY', qualification=protocol.qualification,
                    protocol_identity='frozen', methods={'equal': {'status': 'DATA_LIMITED'}},
                    inference={'status': 'DATA_LIMITED'})
    module.AllocationProtocol = Protocol
    module.replay_allocations = replay
    monkeypatch.setitem(sys.modules, module.__name__, module)
    output = tmp_path / 'out'
    result = run_cross_strategy(inputs, output)
    assert result['methods']['equal']['status'] == 'DATA_LIMITED'
    study = json.loads((output / 'study.json').read_text())
    assert study['strategies'][1]['strategy_id'] == 'b'
    assert json.loads((output / 'definition.json').read_text())['timestamp_semantics'] == 'INTERVAL_START'
