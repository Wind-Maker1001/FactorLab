"""Fresh-process, single-thread allocation measurements using P20-04 size conventions."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from time import perf_counter


def measure(assets, observations, method):
    import numpy as np
    import pandas as pd
    import psutil
    import scipy
    import skfolio
    from threadpoolctl import threadpool_limits
    from factorlab.portfolio.optimizer import OptimizationInput, OptimizerConfig, PortfolioOptimizer
    from factorlab.portfolio._contracts import OptimizationError
    with threadpool_limits(limits=1):
        rng = np.random.default_rng(2004+assets+observations)
        values = rng.normal(0, .008, (observations, 5)) @ rng.normal(0, .4, (5, assets))
        values += rng.normal(0, .005, values.shape)
        names = [f'S{i:04d}' for i in range(assets)]
        returns = pd.DataFrame(values, columns=names, index=pd.date_range('2024-01-01', periods=observations))
        started = perf_counter()
        try:
            result = PortfolioOptimizer(OptimizerConfig(objective=method)).optimize(
                OptimizationInput(tuple(names), '2026-01-01', returns=returns))
            outcome = {'status': 'COMPLETED', 'checks': dict(result.constraint_checks),
                       'variance': result.estimated_variance}
        except OptimizationError as error:
            outcome = {'status': error.status, 'message': str(error)}
        return {'assets': assets, 'observations': observations, 'method': method,
                'elapsed_seconds': perf_counter()-started,
                'peak_working_set_bytes': psutil.Process().memory_info().peak_wset,
                'outcome': outcome, 'versions': {'python': sys.version, 'numpy': np.__version__,
                'pandas': pd.__version__, 'scipy': scipy.__version__, 'skfolio': skfolio.__version__}}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--worker', action='store_true')
    parser.add_argument('--assets', type=int)
    parser.add_argument('--observations', type=int)
    parser.add_argument('--method')
    parser.add_argument('--output')
    args = parser.parse_args()
    if args.worker:
        print(json.dumps(measure(args.assets, args.observations, args.method), allow_nan=False))
    else:
        rows = []
        for assets, observations in ((20, 60), (100, 120)):
            for method in ('minimum_variance', 'risk_parity', 'hrp', 'cvar'):
                command = [sys.executable, '-I', str(Path(__file__).resolve()), '--worker',
                    '--assets', str(assets), '--observations', str(observations), '--method', method]
                result = subprocess.run(command, capture_output=True, text=True, check=True,
                    env={**os.environ, 'OMP_NUM_THREADS': '1', 'OPENBLAS_NUM_THREADS': '1'})
                rows.append(json.loads(result.stdout))
                print(f'{assets}x{observations} {method}: {rows[-1]["outcome"]["status"]}', flush=True)
        with Path(args.output).open('x', encoding='utf-8') as stream:
            json.dump({'protocol': 'P20-04 size/seed/factor fixture; fresh process per cell; one numerical thread',
                       'results': rows}, stream, indent=2, allow_nan=False)
