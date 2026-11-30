"""Finite resource measurement of an existing research process."""
import argparse
import json
from pathlib import Path
import subprocess
import time

import psutil


def measure(pid, seconds):
    process = psutil.Process(pid)
    initial = process.cpu_times()
    initial_threads = {item.id: item.user_time+item.system_time for item in process.threads()}
    psutil.cpu_percent(percpu=True)
    started = time.perf_counter()
    samples = []
    for _ in range(seconds):
        per_core = psutil.cpu_percent(interval=1, percpu=True)
        memory = process.memory_full_info()
        samples.append(dict(elapsed=time.perf_counter()-started, per_core_percent=per_core,
            rss=memory.rss, private=getattr(memory, 'private', None), uss=getattr(memory, 'uss', None),
            threads=process.num_threads(), children=len(process.children(recursive=True))))
    final = process.cpu_times()
    elapsed = time.perf_counter()-started
    thread_deltas = {str(item.id): item.user_time+item.system_time-initial_threads.get(item.id, 0.)
                     for item in process.threads()}
    gpu = subprocess.run(['nvidia-smi', '--query-gpu=name,utilization.gpu,memory.used,memory.total',
                          '--format=csv,noheader'], capture_output=True, text=True)
    return dict(pid=pid, seconds=elapsed, effective_cpu_cores=(final.user+final.system-initial.user-initial.system)/elapsed,
                thread_cpu_seconds=thread_deltas, samples=samples, gpu=gpu.stdout.strip(), gpu_returncode=gpu.returncode)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pid', type=int, required=True)
    parser.add_argument('--seconds', type=int, default=20)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = measure(args.pid, args.seconds)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(result, stream, indent=2)
    print(json.dumps({key: result[key] for key in ('pid', 'seconds', 'effective_cpu_cores', 'gpu')}), flush=True)
