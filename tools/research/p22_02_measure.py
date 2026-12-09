"""Bounded process-tree RSS measurement for a frozen representative study."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import time

import psutil


def measure(plan, output, workers):
    output.mkdir(parents=True, exist_ok=False)
    frozen = json.loads(plan.read_text(encoding='utf-8'))
    command = [sys.executable, '-u', '-I', str(Path(__file__).with_name('p22_02_study.py')),
               'run', '--plan', str(plan), '--output', str(output / 'run'),
               '--workers', str(workers)]
    peak = samples = 0
    started = time.perf_counter()
    with (output / 'run.log').open('w', encoding='utf-8') as log:
        child = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT)
        while child.poll() is None:
            try:
                process = psutil.Process(child.pid)
                processes = [process] + process.children(recursive=True)
            except psutil.NoSuchProcess:
                processes = []
            rss = 0
            for member in processes:
                try:
                    rss += member.memory_info().rss
                except psutil.NoSuchProcess:
                    pass  # Process exit between enumeration and sampling is expected.
            peak = max(peak, rss)
            samples += 1
            try:
                child.wait(timeout=.25)
            except subprocess.TimeoutExpired:
                pass
    result = dict(schema_version=1, scope='FROZEN_REPRESENTATIVE_SUBSET_NOT_FULL_BATCH',
                  candidates=[r['candidate_id'] for r in frozen['candidates']],
                  commit=frozen['commit'], runtime=frozen['component_runtime_sha256'],
                  workers=workers, wall_seconds=time.perf_counter() - started,
                  simultaneous_process_tree_peak_rss_bytes=peak,
                  sample_interval_seconds=.25, samples=samples, exit_code=child.returncode)
    (output / 'measurement.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result), flush=True)
    if child.returncode:
        raise SystemExit(child.returncode)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plan', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--workers', type=int, required=True)
    measure(**vars(parser.parse_args()))
