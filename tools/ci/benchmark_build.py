"""Compare standard build isolation with explicitly installed pinned build tools."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    results = []
    for mode in ('isolated', 'controlled'):
        command = [sys.executable, '-m', 'build', '--outdir', str(output / mode)]
        if mode == 'controlled':
            command.append('--no-isolation')
        started = time.perf_counter()
        with (output / f'{mode}.log').open('w', encoding='utf-8') as log:
            subprocess.run(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=True)
        results.append(dict(mode=mode, seconds=time.perf_counter() - started,
                            artifacts={p.name: p.stat().st_size for p in (output / mode).iterdir()}))
    report = dict(python=sys.version, run_id=os.environ.get('GITHUB_RUN_ID'), results=results,
                  controlled_requires='requirements/ci-package.txt')
    (output / 'build-benchmark.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report), flush=True)


if __name__ == '__main__':
    main()
