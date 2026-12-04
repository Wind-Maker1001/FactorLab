"""Run the P19-07 short/medium, traded-history and independent-account matrix."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    benchmark = Path(__file__).with_name('benchmark_grid_replay.py')
    schedule = Path('docs/validation/p19-06/historical/grid/A-schedule.csv')
    cases = []
    for hours in (72, 720):
        for legacy in (True, False):
            mode = 'legacy' if legacy else 'journal'
            flags = ['--legacy-history'] if legacy else []
            cases.append((f'historical-{hours}-{mode}', ['--hours', str(hours), '--data',
                str(args.data), '--schedule', str(schedule), '--audit', *flags]))
            cases.append((f'synthetic-{hours}-{mode}', ['--hours', str(hours), '--audit', *flags]))
    for legacy in (True, False):
        mode = 'legacy' if legacy else 'journal'
        cases.append((f'traded-historical-1464-{mode}', ['--hours', '1464', '--data',
            str(args.data), '--start', '2024-05-01T00:00:00Z', '--entry-factor', '0.5',
            '--audit', *(['--legacy-history'] if legacy else [])]))
    for legacy in (True, False):
        mode = 'legacy' if legacy else 'journal'
        cases.append((f'partial-historical-720-{mode}', ['--hours', '720', '--data',
            str(args.data), '--start', '2024-05-01T00:00:00Z', '--entry-factor', '0.5',
            '--participation', '0.00000002', '--audit',
            *(['--legacy-history'] if legacy else [])]))
    for workers in (1, 2):
        cases.append((f'independent-5880-workers-{workers}', ['--hours', '5880', '--data',
            str(args.data), '--schedule', str(schedule), '--accounts', '5', '--workers', str(workers)]))
    measurements = {}
    for name, flags in cases:
        output = args.output / name
        result = subprocess.run([sys.executable, str(benchmark), *flags, '--output', str(output)],
                                text=True, capture_output=True)
        (args.output / f'{name}.log').write_text(result.stdout + result.stderr, encoding='utf-8')
        result.check_returncode()
        measurements[name] = json.loads((output / 'measurement.json').read_text())
        print(f'{name}: {measurements[name]["wall_seconds"]:.3f}s', flush=True)
    (args.output / 'measurements.json').write_text(json.dumps(measurements, indent=2) + '\n')


if __name__ == '__main__':
    main()
