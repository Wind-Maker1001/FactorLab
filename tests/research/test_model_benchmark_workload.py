"""Synthetic public submission, admission and current-runtime dispatch."""
import json

import numpy as np
import pandas as pd
import pytest

from factorlab.dataset.identity import json_hash
from factorlab.experiments.model_benchmark_workloads import output_files
from factorlab.experiments.research_batch import execute_task
from factorlab.experiments.research_tasks import validate_manifest
from factorlab.experiments.research_workloads import admission_task
from factorlab.research.model_benchmark.exchange import write_bundle


@pytest.fixture
def submission(tmp_path):
    protocol = {'seeds': [1729], 'features': ['f'], 'factor_score_weights': {'f': 1.0},
                'status': 'IMPLEMENTATION_FROZEN_FINANCIAL_PENDING',
                'admission': {'implementation_test': 'FROZEN_2026_12_04_BEFORE_NEW_TEST_EXECUTION'}}
    (tmp_path / 'protocol.json').write_text(json.dumps(protocol))
    frames = {}
    for role, date in zip(('train', 'valid', 'test'), ('2020-01-01', '2020-02-01', '2020-03-01')):
        frames[role] = pd.DataFrame(dict(date=[date] * 3, symbol=['a', 'b', 'c'],
                                        f=[1., 2., 3.], label=[1., 2., 3.],
                                        economic_label=[.01, .02, .03], sample_weight=np.ones(3)))
    write_bundle(tmp_path / 'matrix', frames, ['f'],
                 identity={'protocol_id': json_hash(protocol), 'feature_id': 'synthetic'})
    inputs = {'definition': 'protocol.json', 'data': 'matrix/manifest.json'}
    inputs.update({f'data_{role}_{suffix}': f'matrix/{role}.{suffix}'
                   for role in frames for suffix in ('csv', 'npz')})
    task = dict(id='arm', entry='model_benchmark', parameters={}, inputs=inputs,
                device='cpu', memory_budget_mb=2048, gpu_memory_limit_mb=None,
                timeout_seconds=30, outputs=sorted(output_files({})))
    return dict(schema_version=1, commit='a' * 40, timeout_seconds=60,
                budget_cu=0, tasks=[task])


def test_public_model_arm(tmp_path, submission):
    validate_manifest(submission, tmp_path)
    task = submission['tasks'][0]
    admitted = admission_task(task, tmp_path)
    assert admitted['parameters']['estimated_host_bytes'] > 512 * 1024**2
    output = tmp_path / 'out'
    output.mkdir()
    execute_task(task, 'cpu', output, tmp_path, 'a' * 40)
    for name in task['outputs']:
        assert (output / name).is_file()
    report = json.loads((output / 'report.json').read_text())
    assert report['checkpoint']['path'] == 'factor_score.json'


@pytest.mark.parametrize('change', ['executable', 'undeclared', 'traversal', 'gpu', 'directory'])
def test_reject_invalid_public_binding(tmp_path, submission, change):
    task = submission['tasks'][0]
    if change == 'executable':
        task['parameters']['python_executable'] = '/usr/bin/python'
    elif change == 'undeclared':
        del task['inputs']['data_test_npz']
    elif change == 'traversal':
        task['inputs']['data_test_npz'] = '../test.npz'
    elif change == 'gpu':
        task['device'] = 'local_gpu'
    else:
        task['outputs'] = ['model']
    with pytest.raises(ValueError):
        validate_manifest(submission, tmp_path)
