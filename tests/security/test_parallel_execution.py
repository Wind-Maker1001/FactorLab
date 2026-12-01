"""Parallel evidence must retain every worker and every required execution."""
import pytest

from tools.ci import sharding


def parallel_evidence():
    nodes = ['tests/a.py::test_one', 'tests/b.py::test_two']
    execution = dict(started=nodes[:], completed=nodes[:], exit_code=0, collection_errors=[],
                     report_errors=[], worker_count=2,
                     workers={f'gw{i}': dict(status='FINISHED', error=None) for i in range(2)},
                     worker_collections={f'gw{i}': nodes[:] for i in range(2)},
                     node_workers=dict(zip(nodes, ['gw0', 'gw1'])))
    return nodes, execution


@pytest.mark.parametrize('attack', ['crash', 'missing_worker', 'missing_collection', 'wrong_collection',
                                   'unknown_worker', 'missing_assignment', 'duplicate', 'unfinished',
                                   'report_error'])
def test_parallel_worker_evidence_rejected(attack):
    nodes, execution = parallel_evidence()
    if attack == 'crash':
        execution['workers']['gw1'].update(status='FAILED', error='crashed')
    elif attack == 'missing_worker':
        del execution['workers']['gw1']
    elif attack == 'missing_collection':
        del execution['worker_collections']['gw1']
    elif attack == 'wrong_collection':
        execution['worker_collections']['gw1'] = nodes[:1]
    elif attack == 'unknown_worker':
        execution['node_workers'][nodes[0]] = 'gw2'
    elif attack == 'missing_assignment':
        del execution['node_workers'][nodes[0]]
    elif attack == 'duplicate':
        execution['started'].append(nodes[0])
    elif attack == 'unfinished':
        execution['workers']['gw1']['status'] = 'RUNNING'
    else:
        execution['report_errors'].append('duplicate phase')
    with pytest.raises(ValueError):
        sharding.verify_execution(dict(selected=nodes), execution,
                                  dict.fromkeys(nodes, 'PASS'), nodes)


def test_parallel_complete_coverage():
    nodes, execution = parallel_evidence()
    sharding.verify_execution(dict(selected=nodes), execution, dict.fromkeys(nodes, 'PASS'), nodes)


def test_unknown_module_estimate_scales_with_nodes_and_local_peers():
    nodes = ['tests/family/a.py::test_one', 'tests/family/a.py::test_two',
             'tests/other/b.py::test_one', 'tests/family/new.py::test_one',
             'tests/family/new.py::test_two', 'tests/family/new.py::test_three']
    plan = sharding.module_plan(nodes, {'tests/family/a.py': 4, 'tests/other/b.py': 1000})
    assert plan['tests/family/new.py'] == dict(seconds=6, status='UNMEASURED')
