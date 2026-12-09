"""Run with pytest; R06D_SOURCE_ROOT and R06D_OUTPUT select the measured side."""
import json
import os
from pathlib import Path
import sys
import time

source = Path(os.environ['R06D_SOURCE_ROOT'])
sys.path[:0] = [str(source / 'src'), str(source / 'tests' / 'integrations')]
from test_binance_demo_grid_network import network_grid
from test_binance_demo_network import wired
from test_demo_grid_supervisor import calibrated_worker
from factorlab.integrations.binance_futures_trading import demo_grid_supervisor as module
from measure_storage import memory, process_io


def test_measure_publications(calibrated_worker, monkeypatch):
    assert Path(module.__file__).is_relative_to(source)
    run, state, _, _ = calibrated_worker
    counts = dict(consumer_projections=0, worker_metrics=0, storage_inventories=0, health_writes=0)
    rows = []
    metrics, storage, write = module.worker_metrics, module._safe_storage_metrics, module._write_health_json

    def measured_metrics(*args):
        counts['worker_metrics'] += 1
        return metrics(*args)

    def measured_storage(*args, **kwargs):
        counts['storage_inventories'] += 1
        return storage(*args, **kwargs)

    def measured_write(*args, **kwargs):
        counts['health_writes'] += 1
        return write(*args, **kwargs)

    monkeypatch.setattr(module, 'worker_metrics', measured_metrics)
    monkeypatch.setattr(module, '_safe_storage_metrics', measured_storage)
    monkeypatch.setattr(module, '_write_health_json', measured_write)

    def rounds(supervisor, state):
        worker = supervisor.feed
        status = worker.consumer.status

        def measured_status():
            counts['consumer_projections'] += 1
            return status()

        monkeypatch.setattr(worker.consumer, 'status', measured_status)
        for index in range(12):
            if index == 10:
                state.seconds += 20
                worker.control.request('PAUSED')
                worker.pause('STALE_ACCOUNT')
                worker.on_pause()
            before = dict(counts)
            before_io = process_io()
            cpu, wall = time.process_time(), time.perf_counter()
            supervisor.report(json.dumps(dict(reason=worker.reason)))
            elapsed, cpu = time.perf_counter() - wall, time.process_time() - cpu
            after_io = process_io()
            rss, pss = memory()
            rows.append(dict(round=index, phase='steady' if index < 10 else 'paused_stale',
                cpu_seconds=cpu, seconds=elapsed, peak_process_rss_bytes=rss,
                sampled_pss_bytes=pss, os_io_delta={key: after_io[key] - before_io[key] for key in before_io},
                **{key: counts[key] - before[key] for key in counts}))

    assert run(rounds) == 0
    Path(os.environ['R06D_OUTPUT']).write_text(json.dumps(dict(source_root=str(source), platform=sys.platform,
        rounds=rows, totals=counts), indent=2) + '\n')
