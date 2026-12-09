"""Measure fresh-process installed import closures and working sets."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

MODULES = (
    'factorlab.trading.portfolio_execution',
    'factorlab.integrations.binance_futures_trading.demo_cli',
    'factorlab.integrations.binance_futures_trading.demo_cloud_runtime',
    'factorlab.integrations.binance_futures_trading.demo_strategy_supervisor',
    'factorlab.integrations.binance_futures_trading.demo_grid_supervisor',
    'factorlab.integrations.binance_futures_trading.azure_strategy_deploy',
    'factorlab.integrations.alpaca.cloud_runtime',
    'factorlab.strategies.worker',
    'factorlab.strategies.grid_restore',
    'funding_policy',
    'volatility_policy',
)
CHILD = '''import importlib,json,sys,time,psutil
process=psutil.Process()
initial=process.memory_info().rss
started=time.perf_counter()
if sys.argv[1] == 'funding_policy':
    module=importlib.import_module('factorlab.strategies.binance_usdm.funding_sensitive_grid')
    module.FundingSensitiveGridCandidate().to_funding_policy()
elif sys.argv[1] == 'volatility_policy':
    module=importlib.import_module('factorlab.strategies.binance_usdm.vol_adaptive_grid')
    module.VolAdaptiveGridCandidate().to_vol_policy(reference_vol_1h=.01)
else:
    module=importlib.import_module(sys.argv[1])
elapsed=time.perf_counter()-started
memory=process.memory_info()._asdict()
print(json.dumps(dict(module=sys.argv[1], origin=module.__file__.replace(sys.prefix, '<venv>'), seconds=elapsed, memory=memory, initial_rss=initial, loaded=sorted(sys.modules))))
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('python', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--repetitions', type=int, default=3)
    parser.add_argument('--modules', nargs='+', default=MODULES)
    args = parser.parse_args()
    env = dict(os.environ)
    for name in ('OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'OMP_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
        env[name] = '1'
    rows = []
    for module in args.modules:
        for repetition in range(args.repetitions):
            result = subprocess.run([str(args.python), '-I', '-c', CHILD, module],
                                    text=True, capture_output=True, env=env, cwd=args.python.parent)
            if result.returncode:
                raise RuntimeError(f'{module}: {result.stderr}')
            row = json.loads(result.stdout)
            row['repetition'] = repetition
            rows.append(row)
    versions = subprocess.check_output([str(args.python), '-m', 'pip', 'list', '--format=json'], text=True)
    args.output.write_text(json.dumps(dict(platform=sys.platform, threads=1, dependencies=json.loads(versions),
                                          measurements=rows), indent=2) + '\n', encoding='utf-8')
    print(json.dumps(dict(output=str(args.output), processes=len(rows))))


if __name__ == '__main__':
    main()
