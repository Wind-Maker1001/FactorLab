"""Offline validation, isolated batch execution, and artifact transport."""

from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import pytest

from factorlab.experiments import research_batch as batch
from factorlab.experiments import research_selection as selection
from factorlab.experiments import research_tasks as tasks
from tests.research.test_cross_strategy_workloads import inputs as cross_strategy_inputs


@pytest.mark.parametrize('entry', ['stationary_bootstrap', 'overfitting', 'permutation_replay'])
def test_statistical_registration(manifest, tmp_path, entry):
    from factorlab.experiments.research_workloads import admission_task, execution_parameters
    (tmp_path / 'definition.json').write_text('{}')
    np.savez(tmp_path / 'data.npz', returns=np.ones((8, 2)))
    task = manifest['tasks'][0]
    task.update(entry=entry, parameters={},
                inputs={'definition': 'definition.json', 'data': 'data.npz'})
    tasks.validate_manifest(manifest, tmp_path)
    assert execution_parameters(task)['output_level'] == 'summary'
    admitted = admission_task(task, tmp_path)
    assert selection._memory(admitted)[0] > 0
    task['device'] = 'local_gpu'
    with pytest.raises(ValueError, match='CPU-only'):
        tasks.validate_manifest(manifest, tmp_path)
    task['device'] = 'cpu'
    task['inputs'].pop('definition')
    with pytest.raises(ValueError, match='missing'):
        tasks.validate_manifest(manifest, tmp_path)


def test_stationary_registered_execution(manifest, tmp_path):
    dates = np.arange('2024-01-01', '2024-02-02', dtype='datetime64[D]')
    (tmp_path / 'definition.json').write_text(json.dumps(dict(weights=[1.0], as_of=str(dates[-1]))))
    np.savez(tmp_path / 'data.npz', returns=np.linspace(-.02, .03, len(dates))[:, None],
             timestamps=dates, available_at=dates)
    output = tmp_path / 'out'
    output.mkdir()
    task = manifest['tasks'][0]
    task.update(entry='stationary_bootstrap', parameters=dict(paths=8, steps=6, batch_size=3),
                inputs={'definition': 'definition.json', 'data': 'data.npz'})
    batch.execute_task(task, 'cpu', output, tmp_path, 'a' * 40)
    report = json.loads((output / 'report.json').read_text())
    assert report['metadata']['config']['model'] == 'stationary_bootstrap'
    with np.load(output / 'samples.npz') as samples:
        assert samples['terminal_values'].shape == (8,)


def test_overfitting_registered_execution(manifest, tmp_path):
    import pandas as pd
    dates = pd.date_range('2024-01-01', periods=32)
    definition = dict(context=dict(dataset_id='data', universe_id='assets', label='net_return',
        label_id='net', benchmark_id='cash', calendar=dates.strftime('%Y-%m-%d').tolist(), holding_days=1),
        search=dict(search_id='search', scope='all attempts', return_definition='daily net',
        cost_definition='included', window_id='history', window_role='HISTORICAL_REUSE',
        source_receipts={'ledger': 'receipt'}, candidates=[
            dict(candidate_id='a', selectable=True, status='COMPLETED'),
            dict(candidate_id='failed', selectable=True, status='FAILED', reason='fit failed')]))
    (tmp_path / 'definition.json').write_text(json.dumps(definition))
    pd.DataFrame(dict(date=dates, a=np.linspace(-.02, .03, len(dates)))).to_csv(tmp_path / 'data.csv', index=False)
    output = tmp_path / 'out'
    output.mkdir()
    task = manifest['tasks'][0]
    task.update(entry='overfitting', parameters={},
                inputs={'definition': 'definition.json', 'data': 'data.csv'})
    batch.execute_task(task, 'cpu', output, tmp_path, 'a' * 40)
    report = json.loads((output / 'report.json').read_text())
    assert report['metadata']['actual_trials'] == 2
    assert not report['metadata']['complete_comparison']
    assert report['metadata']['search']['window_role'] == 'HISTORICAL_REUSE'
    assert report['metrics']['pbo']['status'] == 'NOT_COMPUTABLE'


def test_permutation_registered_dispatch(manifest, tmp_path, monkeypatch):
    import types
    module = types.ModuleType('factorlab.experiments.permutation_workloads')
    observed = {}
    def run(definition_path, data_path, output, **parameters):
        observed.update(definition=definition_path, data=data_path, output=output, parameters=parameters)
        return dict(entry='permutation_replay')
    module.run_permutation_replay = run
    monkeypatch.setitem(sys.modules, module.__name__, module)
    (tmp_path / 'definition.json').write_text('{}')
    np.savez(tmp_path / 'data.npz', close=[1.0])
    output = tmp_path / 'out'
    output.mkdir()
    task = manifest['tasks'][0]
    task.update(entry='permutation_replay', parameters=dict(null_variants=['joint']),
                inputs={'definition': 'definition.json', 'data': 'data.npz'})
    batch.execute_task(task, 'cpu', output, tmp_path, 'a' * 40)
    assert observed['definition'] == tmp_path / 'definition.json'
    assert observed['parameters'] == dict(paths=100, seed=1729, workers=1,
                                         output_level='summary', null_variants=['joint'])


@pytest.mark.parametrize('parameters', [
    {'null_variants': ['unknown']}, {'null_variants': []},
    {'null_variants': ['joint_bar', 'joint_bar']}, {'seed': -1}, {'seed': 2**32},
    {'seed': True}, {'workers': 0}, {'workers': 17}, {'workers': True},
    {'workers': 1.5}, {'paths': 0}, {'output_level': 'unknown'},
])
def test_permutation_manifest_rejects_parameters(manifest, parameters):
    task = manifest['tasks'][0]
    task.update(entry='permutation_replay', parameters=parameters,
                inputs={'definition': 'definition.json', 'data': 'market.npz'})
    with pytest.raises(ValueError):
        tasks.validate_manifest(manifest)


def test_permutation_registered_real_execution(manifest, tmp_path):
    from tests.research.test_strategy_workloads import inputs
    from factorlab.experiments.research_workloads import admission_task
    root, _, _ = inputs(tmp_path)
    task = manifest['tasks'][0]
    task.update(entry='permutation_replay',
        parameters=dict(paths=1, workers=1, seed=1729,
                        null_variants=['joint_bar', 'independent_template'], output_level='summary'),
        inputs={'definition': 'definition.json', 'data': 'market.npz'},
        outputs=['report.json', 'result.json'])
    tasks.validate_manifest(manifest, root)
    assert selection._memory(admission_task(task, root))[0] > 0
    output = tmp_path / 'output'
    output.mkdir()
    batch.execute_task(task, 'cpu', output, root, manifest['commit'])
    for name in task['outputs']:
        assert (output / name).is_file()
    result = json.loads((output / 'result.json').read_text())
    report = json.loads((output / 'report.json').read_text())
    assert report['status'] == result['status'] == 'complete'
    assert result['requested_paths_per_null'] == 1
    assert result['output_policy']['level'] == 'summary'
    assert len(result['paths']) == 2
    assert {row['variant'] for row in result['paths']} == {'joint_bar', 'independent_template'}
    assert all(row['status'] == 'completed' for row in result['paths'])
    assert report['observed'] == result['observed']
    assert report['family'] == result['family']


@pytest.fixture
def manifest():
    return dict(schema_version=1, commit='a' * 40, timeout_seconds=1800,
                budget_cu=2, tasks=[dict(
                    id='first', entry='gbm', parameters=dict(paths=16, steps=2),
                    inputs={}, device='cpu', memory_budget_mb=512,
                    gpu_memory_limit_mb=None, timeout_seconds=30,
                    outputs=['report.json', 'samples.npz'])])


@pytest.mark.parametrize('entry', tuple(entry for entry in tasks.ENTRIES if entry not in tasks.RESEARCH_ENTRIES))
def test_registered_entries(manifest, tmp_path, entry):
    task = manifest['tasks'][0]
    task['entry'] = entry
    if entry == 'static_grid':
        (tmp_path / 'grid.json').write_text('{}')
        task.update(parameters={}, inputs={'definition': 'grid.json'})
    elif entry == 'grid_scan':
        (tmp_path / 'definition.json').write_text('{}')
        np.save(tmp_path / 'prices.npy', np.ones((2, 3)))
        task.update(parameters={}, inputs={'definition': 'definition.json', 'data': 'prices.npy'})
    elif entry == 'benchmark':
        task['parameters'] = {'benchmark': tasks.BENCHMARKS[0]}
    elif entry == 'multi_mechanism':
        (tmp_path / 'definition.json').write_text('{}')
        np.savez(tmp_path / 'data.npz', timestamps=np.arange(2))
        task.update(parameters={'stage':'history'},inputs={'definition':'definition.json','data':'data.npz'})
    assert tasks.validate_manifest(manifest, tmp_path) is manifest


@pytest.mark.parametrize('stage', ['overlay_ablation', 'bh_lifecycle'])
def test_supplement_registered_stages(manifest, tmp_path, stage):
    (tmp_path / 'definition.json').write_text('{}')
    np.savez(tmp_path / 'data.npz', timestamps=np.arange(2))
    manifest['tasks'][0].update(entry='multi_mechanism', parameters={'stage': stage},
        inputs={'definition': 'definition.json', 'data': 'data.npz'})
    assert tasks.validate_manifest(manifest, tmp_path) is manifest


@pytest.mark.parametrize('field,value', [
    ('schema_version', 2), ('commit', 'main'), ('timeout_seconds', float('nan')),
    ('timeout_seconds', True), ('budget_cu', -1), ('budget_cu', float('inf')),
    ('tasks', []),
])
def test_invalid_manifest_fields(manifest, field, value):
    manifest[field] = value
    with pytest.raises(ValueError):
        tasks.validate_manifest(manifest)


@pytest.mark.parametrize('field,value', [
    ('id', '../escape'), ('entry', 'arbitrary_module'), ('device', 'cuda'),
    ('parameters', {'script': 'execute.py'}), ('parameters', {'seed': -1}),
    ('parameters', {'paths': True}), ('parameters', {'steps': 1.5}),
    ('memory_budget_mb', 0), ('gpu_memory_limit_mb', -1),
    ('timeout_seconds', float('inf')), ('outputs', ['../outside']),
    ('outputs', ['same', 'same']), ('inputs', {'definition': 'grid.json'}),
])
def test_invalid_task_fields(manifest, field, value):
    manifest['tasks'][0][field] = value
    with pytest.raises(ValueError):
        tasks.validate_manifest(manifest)


def test_duplicate_ids_and_unknown_fields(manifest):
    manifest['tasks'].append(deepcopy(manifest['tasks'][0]))
    with pytest.raises(ValueError, match='Unique'):
        tasks.validate_manifest(manifest)
    manifest['tasks'].pop()
    manifest['tasks'][0]['command'] = 'arbitrary'
    with pytest.raises(ValueError, match='fields'):
        tasks.validate_manifest(manifest)


@pytest.mark.parametrize('name', ['../outside.npy', '/absolute.npy', 'C:/drive.npy',
                                  'data\\windows.npy', 'a//b.npy', './data.npy',
                                  'secret.json', 'credentials.json', '.env.json', 'code.py'])
def test_input_paths_refuse_escape_and_secrets(tmp_path, name):
    with pytest.raises(ValueError):
        tasks.input_path(tmp_path, name)


def test_input_symlink_refused(tmp_path):
    source = tmp_path / 'data.npy'
    source.write_bytes(b'data')
    link = tmp_path / 'linked.npy'
    try:
        link.symlink_to(source)
    except OSError as exc:
        pytest.skip(f'Symlink creation unavailable: {exc}')
    with pytest.raises(ValueError, match='Symbolic'):
        tasks.input_path(tmp_path, 'linked.npy')


def test_bundle_round_trip_preserves_nested_binary_and_outcomes(tmp_path):
    source = tmp_path / 'source'
    nested = source / 'first' / 'nested'
    nested.mkdir(parents=True)
    (nested / 'samples.npz').write_bytes(bytes(range(256)))
    (source / 'first' / 'worker.log').write_text('retained failure')
    report = {'state': 'PARTIAL', 'outcomes': [{'id': 'first', 'state': 'FAILED'}]}
    batch.bundle_results(source, report)
    unpacked = tmp_path / 'unpacked'
    restored = batch.unpack_results(source, unpacked)
    assert restored['outcomes'] == report['outcomes']
    assert (unpacked / 'first/nested/samples.npz').read_bytes() == bytes(range(256))
    assert (unpacked / 'first/worker.log').read_text() == 'retained failure'


@pytest.mark.parametrize('name', ['../escape', '/absolute', 'C:/drive', 'a\\b', 'a/../b', './file'])
def test_unpack_refuses_malicious_names_before_creating_destination(tmp_path, name):
    (tmp_path / 'report.json').write_text(json.dumps({'artifact_manifest': {'artifact_0': name}}))
    np.savez(tmp_path / 'samples.npz', artifact_0=np.array([1], dtype=np.uint8))
    target = tmp_path / 'unpacked'
    with pytest.raises(ValueError):
        batch.unpack_results(tmp_path, target)
    assert not target.exists()


@pytest.mark.parametrize('kind', ['duplicate', 'index', 'dtype', 'shape'])
def test_unpack_refuses_invalid_bundle(tmp_path, kind):
    index = {'a': 'first/file'}
    arrays = {'a': np.array([1], dtype=np.uint8)}
    if kind == 'duplicate':
        index['b'] = 'first/file'
        arrays['b'] = arrays['a']
    elif kind == 'index':
        arrays['unexpected'] = arrays.pop('a')
    elif kind == 'dtype':
        arrays['a'] = np.array([1], dtype=np.int64)
    else:
        arrays['a'] = np.array([[1]], dtype=np.uint8)
    (tmp_path / 'report.json').write_text(json.dumps({'artifact_manifest': index}))
    np.savez(tmp_path / 'samples.npz', **arrays)
    with pytest.raises(ValueError):
        batch.unpack_results(tmp_path, tmp_path / 'unpacked')


@pytest.fixture
def local_batch(manifest, tmp_path, monkeypatch):
    manifest['tasks'] = [dict(deepcopy(manifest['tasks'][0]), id=name)
                         for name in ('first', 'second', 'third')]
    path = tmp_path / 'manifest.json'
    path.write_text(json.dumps(manifest))
    monkeypatch.setattr(batch, 'installed_commit', lambda commit: {'commit': commit})
    monkeypatch.setattr(selection, 'probe_resources', lambda **kw: {})
    monkeypatch.setattr(selection, 'select_task', lambda task, resources:
                        {'device': 'cpu', 'compute_device': 'cpu'})
    return path, tmp_path / 'result'


def test_batch_continues_after_failure_and_timeout_in_fresh_isolated_workers(local_batch, monkeypatch):
    manifest_path, output = local_batch
    calls = []
    def run(argv, *, timeout, stdout, stderr, cwd=None, env=None, resource_path=None, declared_resources=None):
        if argv[4] == 'bundle':
            assert argv[5:] == ['--source', str(output)]
            assert 0 < timeout <= 1800
            batch.bundle_results(output, json.loads((output / 'state.json').read_text()))
            return 0
        assert env['OMP_NUM_THREADS'] == '1'
        assert argv[:5] == [sys.executable, '-I', '-m',
                            'factorlab.experiments.research_batch', 'worker']
        assert argv[5] == '--spec'
        spec = json.loads(Path(argv[6]).read_text())
        directory = Path(spec['output'])
        assert cwd == directory / 'work'
        assert cwd.is_dir() and not list(cwd.iterdir())
        assert spec['input_root'] == str(manifest_path.parent)
        assert spec['compute_device'] == 'cpu'
        assert 0 < timeout <= 30
        assert stderr == subprocess.STDOUT
        stdout.write('retained worker log\n')
        calls.append(directory)
        if len(calls) == 1:
            from factorlab.experiments.research_service import status
            running = status(output)
            assert running['state'] == 'RUNNING'
            assert running['outcomes'] == []
            return 7
        if len(calls) == 2:
            raise subprocess.TimeoutExpired(argv, timeout)
        for name in spec['task']['outputs']:
            (directory / name).write_bytes(b'{}' if name.endswith('.json') else b'produced')
        return 0
    monkeypatch.setattr(batch, 'run_process', run)
    report = batch.run_batch(manifest_path, output)
    assert report['state'] == 'PARTIAL'
    assert [o['state'] for o in report['outcomes']] == ['FAILED', 'TIMED_OUT', 'SUCCEEDED']
    assert report['outcomes'][0]['exit_code'] == 7
    assert len(set(calls)) == 3
    saved = json.loads((output / 'report.json').read_text())
    assert saved['outcomes'] == report['outcomes']
    unpacked = output.parent / 'unpacked'
    batch.unpack_results(output, unpacked)
    assert (unpacked / 'first/worker.log').read_text() == 'retained worker log\n'
    assert json.loads((unpacked / 'second/status.json').read_text())['state'] == 'TIMED_OUT'


def test_summary_budget_failure_preserves_artifacts_and_continues(local_batch, monkeypatch):
    from factorlab.experiments.lifecycle import artifact_receipt
    from factorlab.experiments.tracker import ExperimentTracker

    manifest_path, output = local_batch
    manifest = json.loads(manifest_path.read_text())
    manifest['tasks'] = manifest['tasks'][:2]
    manifest_path.write_text(json.dumps(manifest))
    originals = {}
    receipts = {}

    def run(argv, **kwargs):
        if argv[4] == 'bundle':
            batch.bundle_results(output, json.loads((output / 'state.json').read_text()))
            return 0
        spec = json.loads(Path(argv[6]).read_text())
        directory = Path(spec['output'])
        payload = {'metrics': {'aggregate': 'x' * 262144}} if spec['task']['id'] == 'first' else {'metrics': {'value': 1}}
        (directory / 'report.json').write_text(json.dumps(payload), encoding='utf-8')
        (directory / 'samples.npz').write_bytes(b'original samples')
        for name in spec['task']['outputs']:
            originals[directory.name, name] = (directory / name).read_bytes()
            receipts[directory.name, name] = artifact_receipt(directory / name)
        return 0

    monkeypatch.setattr(batch, 'run_process', run)
    report = batch.run_batch(manifest_path, output)
    assert report['state'] == 'PARTIAL'
    assert [row['state'] for row in report['outcomes']] == ['FAILED', 'SUCCEEDED']
    first = report['outcomes'][0]
    assert 'SummaryBudgetExceeded' in first['error']
    assert json.loads((output / 'first/status.json').read_text())['error'] == first['error']
    tracker = ExperimentTracker(output / 'tracker')
    recorded = tracker.get_run(first['tracker']['run_id'])['payload']['run']
    assert recorded['status'] == 'FAILED'
    assert recorded['validation']['outcome']['error'] == first['error']
    assert 'financial_summary_reference' not in recorded['validation']
    assert not (output / 'first/financial-summary.json').exists()
    for (task, name), content in originals.items():
        path = output / task / name
        assert path.read_bytes() == content
        assert artifact_receipt(path) == receipts[task, name]
        if task == 'first':
            assert recorded['artifacts'][name] == receipts[task, name]
    assert (output / 'second/financial-summary.json').is_file()


def test_deadline_preserves_completed_outcome_and_starts_no_new_work(local_batch, monkeypatch):
    manifest_path, output = local_batch
    clock = [0.]
    monkeypatch.setattr(batch, 'monotonic', lambda: clock[0])
    calls = []
    def run(argv, **kwargs):
        if argv[4] == 'bundle':
            assert kwargs['timeout'] == 5
            batch.bundle_results(output, json.loads((output / 'state.json').read_text()))
            return 0
        calls.append(argv)
        spec = json.loads(Path(argv[-1]).read_text())
        for name in spec['task']['outputs']:
            (Path(spec['output']) / name).write_bytes(b'{}' if name.endswith('.json') else b'completed output')
        clock[0] = 15
        return 0
    monkeypatch.setattr(batch, 'run_process', run)
    report = batch.run_batch(manifest_path, output, timeout=20)
    assert len(calls) == 1
    assert [o['state'] for o in report['outcomes']] == ['SUCCEEDED', 'NOT_STARTED', 'NOT_STARTED']
    assert all(o['reason'] == 'BATCH_TIME_OR_CU_BUDGET' for o in report['outcomes'][1:])
    assert not (output / 'second').exists()
    assert not (output / 'third').exists()
    assert report['state'] == 'PARTIAL'


def test_probe_consuming_deadline_prevents_worker_launch(local_batch, monkeypatch):
    manifest_path, output = local_batch
    clock = [0.]
    monkeypatch.setattr(batch, 'monotonic', lambda: clock[0])
    def probe(**kwargs):
        clock[0] = 15
        return {}
    monkeypatch.setattr(selection, 'probe_resources', probe)
    commands = []
    def run(argv, **kwargs):
        commands.append(argv)
        assert argv[4] == 'bundle'
        assert kwargs['timeout'] == 5
        batch.bundle_results(output, json.loads((output / 'state.json').read_text()))
        return 0
    monkeypatch.setattr(batch, 'run_process', run)
    report = batch.run_batch(manifest_path, output, timeout=20)
    assert len(commands) == 1
    assert all(o['state'] == 'NOT_STARTED' for o in report['outcomes'])
    assert not (output / 'first/worker.json').exists()


@pytest.mark.parametrize('status', ['COMPLETED', 'PARTIAL', 'FAILED'])
def test_benchmark_caps_configuration_and_retains_partial_report(tmp_path, manifest, monkeypatch, status):
    from factorlab.experiments import monte_carlo_benchmark as benchmark
    task = dict(manifest['tasks'][0], entry='benchmark',
                parameters={'benchmark': tasks.BENCHMARKS[0]},
                memory_budget_mb=384, gpu_memory_limit_mb=256, timeout_seconds=12)
    resources = tmp_path / 'resources'
    resources.mkdir()
    (resources / (tasks.BENCHMARKS[0] + '.json')).write_text(json.dumps(dict(
        cells=[dict(gpu_memory_limit_mb=128), dict(gpu_memory_limit_mb=1024)])))
    monkeypatch.setattr(batch, 'files', lambda package: tmp_path)
    seen = []
    def run_study(config, output, **kwargs):
        seen.append(config)
        assert config['host_memory_budget_mb'] == 384
        assert config['budget_seconds'] == 12
        assert [cell['gpu_memory_limit_mb'] for cell in config['cells']] == [128, 256]
        return dict(status=status, outcomes=[dict(state='TIMED_OUT')])
    monkeypatch.setattr(benchmark, 'run_study', run_study)
    if status == 'COMPLETED':
        batch.execute_task(task, 'cpu', tmp_path, tmp_path, manifest['commit'])
    else:
        with pytest.raises(RuntimeError, match='incomplete'):
            batch.execute_task(task, 'cpu', tmp_path, tmp_path, manifest['commit'])
    assert len(seen) == 1
    report = json.loads((tmp_path / 'report.json').read_text())
    assert report['status'] == status
    assert report['outcomes'] == [dict(state='TIMED_OUT')]


def test_worker_verifies_declared_outputs(tmp_path, manifest, monkeypatch):
    output = tmp_path / 'output'
    output.mkdir()
    spec = tmp_path / 'worker.json'
    spec.write_text(json.dumps(dict(output=str(output), commit=manifest['commit'],
        compute_device='cpu', input_root=str(tmp_path), task=manifest['tasks'][0])))
    monkeypatch.setattr(batch, 'installed_commit', lambda commit: {})
    monkeypatch.setattr(batch, 'environment', lambda device: {'device': device})
    monkeypatch.setattr(batch, 'execute_task', lambda *args: (output / 'report.json').write_text('{}'))
    with pytest.raises(RuntimeError, match='samples.npz'):
        batch.worker(spec)
    observed = json.loads((output / 'environment.json').read_text())
    assert observed['device'] == 'cpu'
    assert 'pools_after_execution' in observed['numerical_threads']


@pytest.mark.parametrize('entry, expected', [
    ('model_benchmark', ()),
    ('v179_v182_ridge', ('maintenance-ridge',)),
    ('gbm', None),
    ('credit_risk', ('research', 'research-econometrics')),
    ('cross_strategy', ('research-portfolio',)),
])
def test_worker_preserves_entry_dependency_selection(tmp_path, monkeypatch, entry, expected, cross_strategy_inputs):
    output = tmp_path / 'output'
    output.mkdir()
    spec = tmp_path / 'worker.json'
    spec.write_text(json.dumps(dict(output=str(output), commit='a' * 40,
        compute_device='cpu', input_root=str(tmp_path), task=dict(entry=entry, outputs=[],
            inputs={key: path.name for key, path in cross_strategy_inputs.items()}))))
    observed = []
    monkeypatch.setattr(batch, 'installed_commit', lambda commit: {})
    def environment(device, *, extras=None):
        observed.append(extras)
        return dict(device=device)
    monkeypatch.setattr(batch, 'environment', environment)
    monkeypatch.setattr(batch, 'execute_task', lambda *args: None)
    batch.worker(spec)
    assert observed == [expected]


def test_model_worker_metadata_does_not_require_mc_distributions(tmp_path, monkeypatch):
    import scipy
    output = tmp_path / 'output'
    output.mkdir()
    spec = tmp_path / 'worker.json'
    spec.write_text(json.dumps(dict(output=str(output), commit='a' * 40,
        compute_device='cpu', input_root=str(tmp_path),
        task=dict(entry='model_benchmark', outputs=[]))))
    monkeypatch.setattr(batch, 'installed_commit', lambda commit: {})
    monkeypatch.setattr(batch, 'execute_task', lambda *args: None)
    monkeypatch.setattr(batch.metadata, 'metadata', lambda name: {'Requires-Python': '>=3.13'})
    monkeypatch.setattr(batch.metadata, 'requires', lambda name: [
        'numpy>=1', 'scipy>=1', 'missing-mc-native>=1; extra == "monte-carlo-native"',
        'missing-mc-benchmark>=1; extra == "monte-carlo-benchmark"'])
    versions = {'numpy': np.__version__, 'scipy': scipy.__version__}
    def version(name):
        if name not in versions:
            raise batch.metadata.PackageNotFoundError(name)
        return versions[name]
    monkeypatch.setattr(batch.metadata, 'version', version)
    batch.worker(spec)
    assert json.loads((output / 'environment.json').read_text())['dependency_constraints_validated']


@pytest.mark.parametrize('module, argv', [
    ('factorlab.cli', ['--help']),
    ('factorlab.cli', ['cross-market', '--help']),
    ('factorlab.cross_market.cli', ['cross-market', '--help']),
])
def test_core_help_does_not_import_research_dependencies(module, argv):
    script = '''
import importlib.abc
import runpy
import sys
class RejectResearch(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in {'numpy', 'pandas', 'scipy', 'sklearn', 'matplotlib', 'yaml', 'pyarrow', 'exchange_calendars'}:
            raise AssertionError('help imported optional dependency: ' + fullname)
sys.meta_path.insert(0, RejectResearch())
sys.path.insert(0, sys.argv.pop(1))
sys.argv = [sys.argv[1], *sys.argv[2:]]
runpy.run_module(sys.argv[0], run_name='__main__')
'''
    result = subprocess.run([sys.executable, '-c', script,
                             str(Path(__file__).resolve().parents[2] / 'src'), module, *argv],
                            text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    assert 'usage:' in result.stdout


def test_start_task_preserves_utf8_definition_bytes(tmp_path, manifest, monkeypatch):
    from factorlab.experiments import research_records
    from hashlib import sha256
    content = b'{\r\n  "name": "caf\xc3\xa9"\r\n}\r\n'
    (tmp_path / 'definition.json').write_bytes(content)
    task = deepcopy(manifest['tasks'][0])
    task.update(entry='gbm', inputs={'definition': 'definition.json'})
    captured = {}
    def start(tracker, experiment_id, run_id, definition, **kwargs):
        captured.update(definition=definition, **kwargs)
        return captured
    monkeypatch.setattr(research_records, 'start_run', start)
    research_records.start_task(task, manifest, tmp_path / 'manifest.json',
                                tmp_path / 'output', {})
    definition = captured['definition']
    text = definition['parameters']['definition_sources']['definition']
    assert text.encode('utf-8') == content
    assert sha256(text.encode('utf-8')).hexdigest() == definition['dataset']['inputs']['definition']['sha256']
    assert captured['validation']['strict_reuse']['supported'] is False
