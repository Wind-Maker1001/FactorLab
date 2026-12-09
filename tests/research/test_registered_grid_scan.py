"""Frozen historical/MC paths and candidate economics through the registered entry."""
from dataclasses import replace
import json
from pathlib import Path

import numpy as np
import pytest

from factorlab.experiments.grid_batch import batches
from factorlab.experiments.grid_parameter_space import describe
from factorlab.research.grid_simulation.scan import METRICS, passive_paths, reduce_paths, summarize
from factorlab.experiments.research_batch import execute_task
from factorlab.experiments.research_selection import select_task
from factorlab.experiments.research_tasks import validate_manifest
from factorlab.experiments.research_workloads import admission_task
from factorlab.research.grid_simulation import simulate

ROOT = Path(__file__).parents[2]


def prepare(tmp_path, prices):
    from tests.research.test_grid_parameter_study import synthetic_base
    base = synthetic_base()
    configs = [('baseline', base), ('arithmetic', replace(base, grid=replace(base.grid, mode='arithmetic')))]
    (tmp_path / 'definition.json').write_text(json.dumps({
        'configurations': {key: describe(config) for key, config in configs}}))
    np.save(tmp_path / 'prices.npy', prices)
    task = dict(id='scan', entry='grid_scan', parameters={'batch_size': 2},
        inputs={'definition': 'definition.json', 'data': 'prices.npy'}, device='cpu',
        memory_budget_mb=1024, gpu_memory_limit_mb=None, timeout_seconds=60,
        outputs=['report.json', 'baseline.npy', 'arithmetic.npy'])
    return configs, task


@pytest.mark.parametrize('source', ['history', 'mc'])
def test_registered_scan_matches_direct_pathwise_economics(tmp_path, source):
    if source == 'history':
        prices = np.array([[200., 180., 190., 180., 200.],
                           [200., 210., 200., 220., 180.],
                           [200., 205., 206., 207., 208.]])
    else:
        from tests.research.test_mc_grid_tail_convergence import settings
        definition, _, _ = settings()
        definition['dataset'].update(initial_price=200., drift=0., volatility=.01)
        definition['experiment']['steps'] = 12
        prices = np.concatenate([p for _, p in batches(definition, 5, 2, 1729)])
    configs, task = prepare(tmp_path, prices)
    manifest = dict(schema_version=1, commit='0' * 40, timeout_seconds=120, budget_cu=0, tasks=[task])
    validate_manifest(manifest, tmp_path)
    admitted = admission_task(task, tmp_path)
    assert admitted['parameters']['paths'] == len(prices)
    assert admitted['parameters']['steps'] == prices.shape[1] - 1
    assert select_task(admitted, {'host_available_bytes': 2**32, 'gpus': []})['device'] == 'cpu'
    output = tmp_path / 'output'
    output.mkdir()
    execute_task(task, 'cpu', output, tmp_path, '0' * 40)
    report = json.loads((output / 'report.json').read_text())
    for key, config in configs:
        result = simulate(prices, config, backend='cpu', trace=True, collect_fills=False)
        expected = reduce_paths(result, prices, config)
        np.testing.assert_array_equal(np.load(output / f'{key}.npy'), expected)
        np.testing.assert_array_equal(np.load(output / f'{key}-hold.npy'), passive_paths(prices, config))
        np.testing.assert_array_equal(np.load(output / f'{key}-endowed.npy'), passive_paths(prices, config, endowed=True))
        assert report['summaries'][key] == summarize(expected)
    assert report['metrics'] == list(METRICS)


def test_scan_refuses_accelerators_and_insufficient_memory(tmp_path):
    _, task = prepare(tmp_path, np.array([[200., 180., 200.]]))
    admitted = admission_task(task, tmp_path)
    for device in ('local_gpu', 'colab'):
        with pytest.raises(ValueError, match='CPU-only'):
            validate_manifest(dict(schema_version=1, commit='0' * 40,
                timeout_seconds=120, budget_cu=1, tasks=[dict(task, device=device)]), tmp_path)
        with pytest.raises(ValueError, match='CPU-only'):
            select_task(dict(admitted, device=device), {'host_available_bytes': 2**32, 'gpus': []})
    with pytest.raises(RuntimeError, match='memory'):
        select_task(dict(admitted, memory_budget_mb=1), {'host_available_bytes': 2**32, 'gpus': []})


def test_scan_rejects_unfrozen_quotes_and_colliding_ids(tmp_path):
    _, task = prepare(tmp_path, np.array([[200., 180.1234567, 200.]]))
    output = tmp_path / 'output'
    output.mkdir()
    with pytest.raises(ValueError, match='six-decimal'):
        execute_task(task, 'cpu', output, tmp_path, '0' * 40)
    definition = json.loads((tmp_path / 'definition.json').read_text())
    definition['configurations']['cash'] = definition['configurations']['baseline']
    (tmp_path / 'definition.json').write_text(json.dumps(definition))
    with pytest.raises(ValueError, match='collide'):
        admission_task(task, tmp_path)
