"""Run the fixed PM-04 isolated matrix, one fresh constrained cgroup per case."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[2]


def cases():
    for contracts in (100, 1000, 5000, 10000):
        for degree in (1, 4):
            for mode in ('incremental', 'full'):
                yield f'{contracts}-{degree}-{mode}', [
                    '--contracts', str(contracts), '--degree', str(degree), '--mode', mode,
                    '--messages', '20000' if mode == 'incremental' else '200']
    for batch in (1, 64):
        yield f'sqlite-{batch}', ['--contracts', '1000', '--messages', '10000', '--sqlite-batch', str(batch)]
    yield 'logging', ['--contracts', '1000', '--messages', '10000', '--logging']
    yield 'paced-1000', ['--contracts', '1000', '--messages', '20000', '--rate', '1000']
    yield 'paced-10000', ['--contracts', '10000', '--degree', '4', '--messages', '50000', '--rate', '10000']
    yield 'profile', ['--contracts', '10000', '--degree', '4', '--messages', '10000', '--profile']
    yield 'long', ['--contracts', '10000', '--degree', '4', '--messages', '600000', '--rate', '1000',
                   '--sqlite-batch', '64', '--logging', '--sample-seconds', '30']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--cases', nargs='+')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    plan = []
    for name, options in cases():
        if args.cases and name not in args.cases:
            continue
        command = ['systemd-run', '--quiet', '--wait', '--pipe', '--collect',
                   '--unit=factorlab-pm04-' + uuid4().hex[:12],
                   '--property=MemoryMax=1G', '--property=MemorySwapMax=0', '--property=CPUQuota=200%',
                   '--working-directory=' + str(ROOT), '--setenv=PYTHONPATH=src:.',
                   sys.executable, '-m', 'tools.evidence.pm04_benchmark',
                   '--output', str((args.output / (name + '.json')).resolve()), *options]
        plan.append(dict(name=name, command=command))
        subprocess.run(command, check=True)
    (args.output / 'commands.json').write_text(json.dumps(plan, indent=2))


if __name__ == '__main__':
    main()
