"""Focused resource admission and measurement tests."""
import os

import pytest

from factorlab.compute.parallel import single_thread_blas_env
from factorlab.experiments import research_resources as resources


def test_blas_child_environment_does_not_mutate_parent(monkeypatch):
    monkeypatch.setenv('OMP_NUM_THREADS', '8')
    limits = single_thread_blas_env()
    assert limits['OMP_NUM_THREADS'] == '1'
    assert limits['OPENBLAS_NUM_THREADS'] == '1'
    assert os.environ['OMP_NUM_THREADS'] == '8'


def test_cpu_demand_counts_nested_threads():
    assert resources.worker_cpu_demand(3, blas_threads=4) == 12
    with pytest.raises(ValueError):
        resources.worker_cpu_demand(1.5)


def test_physical_probe_does_not_call_logical_count_physical(monkeypatch):
    import psutil
    monkeypatch.setattr(psutil, 'cpu_count', lambda logical=True: 16 if logical else None)
    host = resources.probe_host_resources()
    assert host.physical_cpus is None
    assert host.logical_cpus == 16
    assert host.total_memory_bytes >= host.available_memory_bytes > 0


def test_tree_measurement_does_not_claim_enforcement():
    pytest.importorskip('psutil')
    result, measurement = resources.supervise_process_tree(os.getpid(), lambda: 42)
    assert result == 42
    receipt = measurement.as_dict()
    assert receipt['enforced'] == {}
    assert receipt['measured']['gpu'] is None
    assert receipt['measured']['scope'] == 'sampled_process_tree'


def test_cpu_admission_refuses_internal_oversubscription(monkeypatch):
    from factorlab.experiments import research_selection
    monkeypatch.setattr(research_selection, '_memory', lambda task: (1, 0, {}))
    task = {'device': 'cpu', 'entry': 'benchmark', 'memory_budget_mb': 64,
            'timeout_seconds': 10, 'parameters': {'workers': 9, 'cells': []}}
    with pytest.raises(research_selection.ResourceRefusal, match='CPU demand 9 exceeds 8'):
        research_selection.select_task(task, {'host_available_bytes': 1024**3,
                                             'physical_cpus': 8, 'gpus': []})
