import importlib.util
import os
from pathlib import Path
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor


SPEC = importlib.util.spec_from_file_location(
    "runtime_capacity", Path(__file__).parents[2] / "tools/evidence/runtime_capacity.py")
capacity = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(capacity)


def test_live_worker_spawned_by_host_thread():
    with ThreadPoolExecutor(max_workers=1) as pool:
        child = pool.submit(subprocess.Popen, [sys.executable, '-I', '-c',
                            'import sys; print("ready", flush=True); sys.stdin.read()'],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE).result()
        try:
            assert child.stdout.readline() == b'ready\n'
            result = capacity.snapshot(pids=[os.getpid()])
            worker = next(row for row in result['processes'] if row['pid'] == child.pid)
            assert worker['role'] == 'worker'
            assert worker['rss_kib'] > 0
            assert worker['cgroup']['memory.current'] > 0
        finally:
            child.communicate(b'', timeout=10)


