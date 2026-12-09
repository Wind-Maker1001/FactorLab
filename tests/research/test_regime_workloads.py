"""Public manifest admission and actual complete regime-account execution."""
import json
from pathlib import Path
import runpy

import pandas as pd
import pytest

from factorlab.experiments.regime_workloads import study_inputs
from factorlab.experiments.research_batch import execute_task
from factorlab.experiments.research_tasks import input_path, load_manifest, validate_manifest
from factorlab.experiments.research_workloads import admission_task
from factorlab.experiments.tracker import ExperimentTracker

ROOT = Path(__file__).parents[2]
COMMIT = '20472893ad236c88bce02388889b0f9f94c73cf6'


@pytest.fixture
def submission(tmp_path):
    prepare = runpy.run_path(str(ROOT / 'tools/research/prepare_regime_entry_smoke.py'))['prepare']
    from .regime_synthetic import study_configuration
    specification = tmp_path / 'specification.json'
    specification.write_text(json.dumps(study_configuration()), encoding='utf-8')
    path = prepare(tmp_path / 'input', COMMIT, specification)
    manifest = load_manifest(path)
    task = manifest['tasks'][0]
    inputs = {key: input_path(path.parent, name) for key, name in task['inputs'].items()}
    return manifest, task, inputs, path.parent


def test_partition_binding_and_cpu_admission(submission):
    manifest, task, inputs, root = submission
    spec, data = study_inputs(inputs)
    assert data == root / 'data'
    assert spec['qualification'] == 'CONDITIONAL_SYNTHETIC'
    admitted = admission_task(task, root)
    assert admitted['parameters']['estimated_host_bytes'] > 0
    omitted = dict(inputs)
    omitted.pop(next(key for key in inputs if key.startswith('data_')))
    with pytest.raises(ValueError, match='exactly'):
        study_inputs(omitted)
    task['parameters']['rescue_window'] = True
    with pytest.raises(ValueError, match='parameters'):
        validate_manifest(manifest)
    task['parameters'].clear()
    task['device'] = 'local_gpu'
    with pytest.raises(ValueError, match='CPU-only'):
        validate_manifest(manifest)


def test_grid_only_absolute_geometry_unfunded_audit(submission, tmp_path):
    from dataclasses import asdict
    from factorlab.strategies.grid import GridConfig
    _, task, inputs, root = submission
    spec = json.loads(inputs['definition'].read_text())
    spec.update(engines=['grid'], signal_candidates=[])
    config = GridConfig(mode='geometric', lower=80., upper=120., levels=8,
        initial_price=100., initial_cash=1000., initial_inventory=0,
        quantity=10, max_inventory=100, max_cash_committed=1000.,
        max_turnover=1000., max_drawdown=.9, breakout='pause',
        order_ttl=100, expiry_reseed_limit=20, expiry_reseed_interval=100)
    spec['grid'] = dict(config=asdict(config), funding=False, rules=dict(
        quantity_unit='0.01', step_size='0.01', tick_size='0.01',
        min_quantity='0.01', min_notional='1'))
    inputs['definition'].write_text(json.dumps(spec))
    task['parameters'] = dict(output_level='audit', workers=1)
    output = tmp_path / 'absolute'
    output.mkdir()
    execute_task(task, 'cpu', output, root, COMMIT)
    report = json.loads((output / 'report.json').read_text())
    assert set(report['metrics']) == {'grid'}
    for arm in report['metrics']['grid']:
        metrics = report['metrics']['grid'][arm]
        assert metrics['grid_config']['lower'] == 80.
        assert metrics['grid_config']['initial_price'] == 100.
        assert metrics['funding'] == 0
        assert metrics['funding_events'] == 0
        hourly = pd.read_csv(output / 'study/grid/test' / arm / 'hourly.csv')
        assert (hourly.equity - hourly.cash - hourly.unrealized).abs().max() < 1e-8
        assert (output / 'study/grid/test' / arm / 'account-audit.json').is_file()


def test_real_execute_task_retains_accounts_search_and_tracker(submission, tmp_path):
    manifest, task, _, root = submission
    from factorlab.experiments.research_records import start_task, finish_task
    batch = tmp_path / 'batch'
    record = start_task(task, manifest, root / 'manifest.json', batch, {})
    output = batch / task['id']
    output.mkdir()
    execute_task(task, 'cpu', output, root, COMMIT)
    finish_task(record, output, dict(state='SUCCEEDED'))
    report = json.loads((output / 'report.json').read_text())
    assert report['status'] == 'COMPLETED'
    assert report['qualification'] == 'CONDITIONAL_SYNTHETIC'
    assert report['metrics']['grid']['A']['fills'] > 0
    assert report['metrics']['signal']['A']['fills'] > 0
    for kind in ('grid', 'signal'):
        for arm in ('A', 'B', 'C', 'D', 'STATIC'):
            account = pd.read_csv(output / 'study' / kind / 'test' / arm / 'daily.csv')
            assert len(account) == 8
            assert account.timestamp.is_unique
        for family in ('fixed', 'trend', 'risk'):
            evidence = output / 'study' / kind / 'smoke' / family
            assert (evidence / 'declared-search.json').is_file()
            assert (evidence / 'candidate_daily.csv').is_file()
            diagnostics = json.loads((evidence / 'overfitting.json').read_text())
            assert 'SYNTHETIC' in json.dumps(diagnostics)
    tracker = ExperimentTracker(batch / 'tracker')
    run = tracker.get_run(record.run_id)['payload']['run']
    assert run['status'] == 'SUCCEEDED'
    assert run['code']['commit'] == COMMIT
    assert (output / 'study/selection-lock.json').is_file()
    assert len(json.loads((output / 'study/inference.json').read_text())) == 12
