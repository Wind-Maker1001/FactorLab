"""Bounded same-process execution soak; run through p16_capacity --soak."""
import argparse
import ctypes
from ctypes import wintypes as W
import json
from pathlib import Path
import tempfile
import time

import psutil
import pytest


class MemoryCounters(ctypes.Structure):
    _fields_ = [('size', W.DWORD), ('page_faults', W.DWORD)] + [
        (name, ctypes.c_size_t) for name in (
            'peak_working_set', 'working_set', 'quota_peak_paged', 'quota_paged',
            'quota_peak_nonpaged', 'quota_nonpaged', 'pagefile', 'peak_pagefile')]


def main():
    from tests.trading.test_futures_capacity import test_thirty_symbol_rebalance_and_restart
    from tests.integrations.test_strategy_management_v2 import (
        test_two_instances_load_decide_and_recover_independently)

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cycles', type=int, default=30)
    args = parser.parse_args()
    api = ctypes.WinDLL('psapi', use_last_error=True)
    api.GetProcessMemoryInfo.argtypes = [W.HANDLE, ctypes.c_void_p, W.DWORD]
    from factorlab.strategies import loader
    original = loader._terminate_and_reap
    workers = []
    recorded = set()

    def reap(process, *args, **kwargs):
        result = original(process, *args, **kwargs)
        if process is not None and process.pid not in recorded:
            counters = MemoryCounters()
            counters.size = ctypes.sizeof(counters)
            if not api.GetProcessMemoryInfo(process._handle, ctypes.byref(counters), counters.size):
                raise ctypes.WinError(ctypes.get_last_error())
            recorded.add(process.pid)
            workers.append(dict(pid=process.pid, returncode=process.returncode,
                                peak_working_set_bytes=counters.peak_working_set,
                                peak_pagefile_bytes=counters.peak_pagefile))
        return result

    loader._terminate_and_reap = reap
    process = psutil.Process()
    started = time.perf_counter()
    samples = []
    try:
        # Fixed work, not a status-poll loop: 30 complete ten-rebalance/recovery cycles.
        for cycle in range(args.cycles):
            with tempfile.TemporaryDirectory(prefix='p16-soak-') as directory:
                root = Path(directory)
                portfolio = root / 'portfolio'
                portfolio.mkdir()
                test_thirty_symbol_rebalance_and_restart(portfolio)
                strategy = root / 'strategy'
                strategy.mkdir()
                with pytest.MonkeyPatch.context() as patch:
                    test_two_instances_load_decide_and_recover_independently(strategy, patch)
            memory = process.memory_info()
            cpu = process.cpu_times()
            sample = dict(cycle=cycle + 1, elapsed_seconds=time.perf_counter() - started,
                          rss_bytes=memory.rss, private_bytes=memory.private,
                          user_cpu_seconds=cpu.user, kernel_cpu_seconds=cpu.system,
                          completed_workers=len(workers))
            samples.append(sample)
            print(json.dumps(dict(progress=sample)), flush=True)
        assert workers, 'No actual strategy Worker high-water records captured'
        assert all(row['returncode'] == 0 for row in workers)
        print(json.dumps(dict(scope='offline_same_parent_not_cloud_long_run', cycles=args.cycles,
                              parent_pid=process.pid, samples=samples, workers=workers,
                              maximum_worker_peak_working_set_bytes=max(
                                  row['peak_working_set_bytes'] for row in workers))), flush=True)
    finally:
        loader._terminate_and_reap = original


if __name__ == '__main__':
    main()
