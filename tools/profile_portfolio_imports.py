"""Attribute native dependency memory at explicit import boundaries, outside worker acceptance."""
import argparse
import importlib
import json
import os
from pathlib import Path
import sys
import time

for name in ('OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'OMP_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[name] = '1'

import psutil


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--threads', type=int, default=1,
                        help='Numerical thread limit; zero reproduces the sanitized worker default')
    parser.add_argument('--checkpoint', type=Path,
                        help='Genuine continuous portfolio checkpoint for budget allocation profiling')
    args = parser.parse_args()
    for name in ('OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'OMP_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
        if args.threads:
            os.environ[name] = str(args.threads)
        else:
            os.environ.pop(name, None)
    sys.path.insert(0, str(args.source.resolve()))
    process = psutil.Process()
    rows = []

    def snapshot(stage, started):
        rows.append(dict(stage=stage, wall_seconds=time.perf_counter() - started,
                         memory_bytes=process.memory_full_info()._asdict(),
                         loaded_modules=len(sys.modules), process_threads=process.num_threads()))
        args.output.write_text(json.dumps(rows, indent=2), encoding='utf-8')
        print(json.dumps(rows[-1]), flush=True)

    snapshot('interpreter_and_psutil', time.perf_counter())
    for module in ('numpy', 'pandas', 'signal_entry', 'scipy.optimize'):
        started = time.perf_counter()
        importlib.import_module(module)
        snapshot(module, started)
    if args.checkpoint:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
        from factorlab.strategies.risk_budget import risk_budget
        import numpy as np
        state = json.loads(args.checkpoint.read_text(encoding='utf-8'))
        history = np.asarray([row['returns'] for row in state['portfolio']['budget']['history']], dtype=float)
        started = time.perf_counter()
        for _ in range(20):
            weights = risk_budget(history)
        snapshot('twenty_actual_four_variable_budget_solves', started)
        print(json.dumps(dict(history_shape=list(history.shape), history_bytes=history.nbytes,
                              covariance_bytes=4 * 4 * 8, weights=weights.tolist())), flush=True)


if __name__ == '__main__':
    main()
