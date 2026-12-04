"""Exercise both public CPU entries through the real batch execution boundary."""
from copy import deepcopy
import json
from pathlib import Path
import runpy

import pytest

from factorlab.experiments.research_batch import execute_task
from factorlab.experiments.research_records import start_task, finish_task
from factorlab.experiments.research_tasks import load_manifest, validate_manifest
from factorlab.experiments.research_workloads import admission_task


def prepare(tmp_path):
    script = Path(__file__).resolve().parents[2]/'tools/research/prepare_robustness_stress_smoke.py'
    path = runpy.run_path(str(script))['prepare'](tmp_path/'inputs', 'a'*40)
    return path, load_manifest(path)


def test_real_public_entries_and_tracker(tmp_path):
    path, manifest = prepare(tmp_path)
    batch = tmp_path/'batch'
    batch.mkdir()
    for task in manifest['tasks']:
        admitted = admission_task(task, path.parent)
        assert admitted['parameters']['estimated_host_bytes'] <= task['memory_budget_mb']*1024**2
        output = batch/task['id']
        output.mkdir()
        record = start_task(task, manifest, path, batch, {})
        execute_task(task, 'cpu', output, path.parent, manifest['commit'])
        finish_task(record, output, dict(state='SUCCEEDED'))
        report = json.loads((output/'report.json').read_text())
        for name in task['outputs']:
            assert (output/name).is_file()
        run = record.tracker.get_run(record.run_id)['payload']['run']
        assert run['status'] == 'SUCCEEDED'
        assert run['qualification'] == 'SYNTHETIC'
        if task['entry'] == 'parameter_robustness':
            assert report['context']['qualification'] == 'CONDITIONAL_SYNTHETIC'
            assert len(report['search']['candidates']) == 6
            assert report['selections']['composite']['selected_id'] is not None
        else:
            result = json.loads((output/'study/result.json').read_text())
            assert result['all_required_completed']
            assert len(result['runs']) == 2
            assert all(row['metrics']['fill_count'] > 0 for row in result['runs'])
            receipt = json.loads((output/'study/study.json').read_text())
            assert receipt['evidence'] == 'CONDITIONAL_SYNTHETIC'


@pytest.mark.parametrize('entry', ['parameter_robustness', 'strategy_stress'])
def test_cpu_only_and_no_unfrozen_parameters(tmp_path, entry):
    path, manifest = prepare(tmp_path)
    task = next(t for t in manifest['tasks'] if t['entry'] == entry)
    bad = deepcopy(manifest)
    bad['tasks'] = [deepcopy(task)]
    bad['tasks'][0]['device'] = 'local_gpu'
    with pytest.raises(ValueError, match='CPU-only'):
        validate_manifest(bad, path.parent)
    bad['tasks'][0]['device'] = 'cpu'
    bad['tasks'][0]['parameters']['search_more'] = True
    with pytest.raises(ValueError, match='parameters'):
        validate_manifest(bad, path.parent)


def test_nested_stress_budget_is_admitted_before_execution(tmp_path):
    path, manifest = prepare(tmp_path)
    task = next(t for t in manifest['tasks'] if t['entry'] == 'strategy_stress')
    task['memory_budget_mb'] = 512
    with pytest.raises(ValueError, match='memory'):
        admission_task(task, path.parent)
