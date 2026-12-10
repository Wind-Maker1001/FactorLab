"""Registered research submission, execution and parent lifecycle boundaries."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pandas as pd
import pytest

from factorlab.experiments import research_batch as batch
from factorlab.experiments import research_records as records
from factorlab.experiments import research_selection as selection
from factorlab.experiments import research_tasks as tasks
from factorlab.experiments import research_workloads as workloads


def submission(entry, inputs, parameters=None):
    return dict(schema_version=1, commit='a'*40, timeout_seconds=60, budget_cu=0,
        tasks=[dict(id='research', entry=entry, parameters=parameters or {}, inputs=inputs,
            device='cpu', memory_budget_mb=2048, gpu_memory_limit_mb=None,
            timeout_seconds=30, outputs=['report.json'])])


@pytest.mark.parametrize('entry', tasks.RESEARCH_ENTRIES)
def test_registered_entries_validate_and_reject_gpu(tmp_path, entry):
    for name in ('definition.json', 'qualification_manifest.json', 'config.json'):
        (tmp_path/name).write_text('{}')
    inputs = (dict(definition='definition.json', data='qualification_manifest.json')
        if entry == 'factor_research' else dict(config='config.json', data='qualification_manifest.json')
        if entry == 'alpha_discovery' else dict(definition='definition.json', data='definition.json'))
    parameters = dict(stage='freeze', source_names=['factorlab/research/alpha_discovery.py']) if entry == 'alpha_discovery' else {}
    if entry == 'v179_v182_ridge':
        from factorlab.experiments.ridge_workloads import RIDGE_INPUTS
        inputs = {name: f'input-{index}.parquet' for index, name in enumerate(sorted(RIDGE_INPUTS))}
        for path in inputs.values():
            (tmp_path/path).touch()
        parameters = dict(target_month='2026-12', generated_at='2026-12-01T21:01:00+00:00')
    if entry == 'model_lifecycle':
        from tests.research.test_maintenance_models import fixture_configuration
        fixture_configuration(tmp_path)
        inputs = dict(definition='ridge-train.json', data='data.parquet')
        parameters = dict(stage='train')
    if entry == 'strategy_package_replay':
        inputs = {name: name + '.json' for name in
                  ('definition', 'bars', 'calendar', 'securities', 'fees', 'actions')}
    manifest = submission(entry, inputs, parameters)
    if entry in {'cross_strategy', 'model_drift', 'market_economics', 'financial_econometrics', 'strategy_package_replay', 'credit_risk'}:
        manifest['tasks'][0]['outputs'] = ['definition.json', 'study.json']
    if entry == 'model_benchmark':
        from factorlab.experiments.model_benchmark_workloads import output_files
        manifest['tasks'][0]['outputs'] = sorted(output_files(parameters))
    assert tasks.validate_manifest(manifest) is manifest
    for device in ('local_gpu', 'colab'):
        rejected = deepcopy(manifest)
        rejected['tasks'][0]['device'] = device
        with pytest.raises(ValueError, match='CPU-only'):
            tasks.validate_manifest(rejected, tmp_path)


def test_explicit_panel_completeness_and_terminal_funding_only(tmp_path):
    marker = tmp_path/'qualification_manifest.json'
    marker.write_text(json.dumps(dict(symbols={'A': {}})))
    symbol = tmp_path/'A'
    symbol.mkdir()
    for name in ('bars_1h.parquet', 'funding.parquet', 'current_rules.json'):
        (symbol/name).touch()
    inputs = dict(data=marker, data_bars=symbol/'bars_1h.parquet',
        data_funding=symbol/'funding.parquet', data_rules=symbol/'current_rules.json')
    assert tasks.panel_input_root(inputs) == tmp_path
    for name in ('data_bars', 'data_funding', 'data_rules'):
        with pytest.raises(ValueError, match='not declared'):
            tasks.panel_input_root({key: value for key, value in inputs.items() if key != name})
    assert tasks.panel_input_root(dict(terminal_funding=marker, terminal_file=inputs['data_funding']),
        'terminal_funding', funding_only=True) == tmp_path


def test_registered_parameter_defaults():
    assert workloads.execution_parameters(dict(entry='factor_research', parameters={})) == dict(stage='factors')
    assert workloads.execution_parameters(dict(entry='alpha_discovery', parameters=dict(stage='screen'))) == dict(stage='screen')
    assert workloads.execution_parameters(dict(entry='strategy_replay', parameters={})) == dict(output_level='full')
    params = workloads.execution_parameters(dict(entry='tier2_mc', parameters=dict(paths=3)))
    assert params == dict(paths=3, steps=252, seed=1729, workers=1, model='sync_mbb',
        block_size=20, output_level='summary')


def test_execute_task_real_tiny_factor_qualification(tmp_path):
    data = tmp_path/'data'
    symbol = data/'A'
    symbol.mkdir(parents=True)
    (data/'qualification_manifest.json').write_text(json.dumps(dict(symbols={'A': dict(errors=[])})))
    index = pd.date_range('2024-01-01', periods=24, freq='h', tz='UTC')
    bars = pd.DataFrame(dict(open_time=index, **{key: [100.]*24 for key in
        ('open', 'high', 'low', 'close', 'volume', 'quote_volume', 'taker_buy_volume', 'taker_buy_quote_volume')}))
    bars.to_parquet(symbol/'bars_1h.parquet')
    pd.DataFrame(dict(funding_time=index[:1], funding_rate=[0.], mark_price=[100.])).to_parquet(symbol/'funding.parquet')
    task = submission('factor_research', dict(data='data/qualification_manifest.json',
        data_bars='data/A/bars_1h.parquet', data_funding='data/A/funding.parquet'),
        dict(stage='qualify'))['tasks'][0]
    output = tmp_path/'result'
    output.mkdir()
    batch.execute_task(task, 'cpu', output, tmp_path, 'a'*40)
    report = json.loads((output/'report.json').read_text())
    assert report['statistics_assets'] == 1
    assert report['complete_24h_asset_days'] == 1
    assert report['fresh_oos'] is False


def test_execute_task_alpha_freeze_under_existing_output(tmp_path):
    (tmp_path/'qualification_manifest.json').write_text('{"symbols": {}}')
    (tmp_path/'config.json').write_text('{"data": {"symbols": []}}')
    task = submission('alpha_discovery', dict(config='config.json', data='qualification_manifest.json'),
        dict(stage='freeze', source_names=['factorlab/research/alpha_discovery.py']))['tasks'][0]
    output = tmp_path/'result'
    output.mkdir()
    tasks.validate_manifest(submission('alpha_discovery', task['inputs'], task['parameters']), tmp_path)
    batch.execute_task(task, 'cpu', output, tmp_path, 'a'*40)
    report = json.loads((output/'report.json').read_text(), parse_constant=lambda value: pytest.fail(value))
    assert report['stage'] == 'freeze'
    assert (output/'study/contract.json').is_file()


@pytest.mark.parametrize('names', [None, [], [''], ['factorlab/research/alpha_discovery.py'] * 2,
    ['../alpha.py'], ['/factorlab/research/alpha_discovery.py'],
    ['factorlab/research/missing_source.py'], ['factorlab/research/alpha_discovery.json'],
    'factorlab/research/alpha_discovery.py', [42]])
def test_alpha_freeze_rejects_invalid_source_names(names):
    parameters = dict(stage='freeze')
    if names is not None:
        parameters['source_names'] = names
    with pytest.raises(tasks.ManifestError) as caught:
        tasks.validate_manifest(submission('alpha_discovery',
            dict(config='config.json', data='qualification_manifest.json'), parameters))
    assert caught.value.path.startswith('/tasks/0/parameters/source_names')


def test_alpha_freeze_keeps_unknown_parameter_rejection():
    parameters = dict(stage='freeze', source_names=['factorlab/research/alpha_discovery.py'], unexpected=True)
    with pytest.raises(tasks.ManifestError) as caught:
        tasks.validate_manifest(submission('alpha_discovery',
            dict(config='config.json', data='qualification_manifest.json'), parameters))
    assert caught.value.code == 'UNKNOWN_PARAMETER'


@pytest.mark.parametrize('remote', [False, True])
@pytest.mark.parametrize('state', ['SUCCEEDED', 'FAILED', 'TIMED_OUT', 'NOT_STARTED'])
def test_parent_records_start_and_every_terminal_state(tmp_path, monkeypatch, state, remote):
    manifest = submission('gbm' if remote else 'factor_research', {},
                          {} if remote else dict(stage='qualify'))
    manifest['budget_cu'] = 1.
    manifest['tasks'][0]['device'] = 'auto' if remote else 'cpu'
    rate, balance = (2., 3.) if remote else (0., 0.)
    marker = tmp_path/'manifest.json'
    marker.write_text('{}')
    monkeypatch.setattr(batch, 'load_manifest', lambda path: manifest)
    monkeypatch.setattr(batch, 'installed_commit', lambda commit: dict(commit=commit))
    monkeypatch.setattr(selection, 'probe_resources', lambda **kwargs: {})
    monkeypatch.setattr(selection, 'select_task', lambda *args: dict(device='cpu', compute_device='cpu'))
    monkeypatch.setattr(workloads, 'admission_task', lambda task, root: task)
    events = []
    record = SimpleNamespace(experiment_id='experiment', run_id='run')
    def start_task(task, manifest, manifest_path, output, identities, *, remote=False,
                   cu_rate_per_hour=0., cu_balance=0., attempt_id=None, directory=None, recovery_identity=None):
        assert (remote, cu_rate_per_hour, cu_balance) == (expected_remote, rate, balance)
        events.append('start')
        return record
    expected_remote = remote
    monkeypatch.setattr(records, 'start_task', start_task)
    monkeypatch.setattr(records, 'finish_task', lambda record, directory, outcome:
        events.append(outcome['state']))
    if state == 'NOT_STARTED':
        values = iter([0., 100., 101., 102.])
        monkeypatch.setattr(batch, 'monotonic', lambda: next(values))
    def run(command, **kwargs):
        if 'bundle' in command:
            return 0
        if state == 'TIMED_OUT':
            raise subprocess.TimeoutExpired(command, 1)
        return 0 if state == 'SUCCEEDED' else 1
    monkeypatch.setattr(batch, 'run_process', run)
    report = batch.run_batch(marker, tmp_path/'batch', remote=remote,
                             cu_rate_per_hour=rate, cu_balance=balance)
    assert events == ['start', state]
    assert report['outcomes'][0]['state'] == state
    assert report['outcomes'][0]['tracker']['run_id'] == 'run'
    assert report['remote'] is remote


@pytest.mark.parametrize('remote', [False, True])
def test_task_reproduction_preserves_execution_mode_and_cu(tmp_path, remote):
    manifest = submission('factor_research', {}, dict(stage='qualify'))
    marker = tmp_path/'manifest.json'
    marker.write_text(json.dumps(manifest))
    output = tmp_path/'batch'
    record = records.start_task(manifest['tasks'][0], manifest, marker, output, {},
                               remote=remote, cu_rate_per_hour=2., cu_balance=3.)
    command = record.command
    assert command[:4] == [records.sys.executable, '-I', '-m',
                           'factorlab.experiments.research_batch']
    assert command[4] == ('remote' if remote else 'local')
    assert command[5:9] == ['--manifest', str(marker), '--output', str(tmp_path/'batch-replay')]
    assert command[9:] == (['--cu-rate-per-hour', '2.0', '--cu-balance', '3.0'] if remote else [])
