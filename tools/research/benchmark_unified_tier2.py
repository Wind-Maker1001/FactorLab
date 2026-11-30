"""Paired real-calibration Tier-2 worker throughput across indicator adapters."""
import argparse
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
from time import perf_counter, process_time
import types

for name in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[name] = '1'
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from benchmark_p13_01 import calibration, mc, np
from factorlab.research.external_validation import tier2_indicators
from validate_p14_01 import MODELS


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--paths', type=int, default=32)
    parser.add_argument('--repeats', type=int, default=3)
    parser.add_argument('--baseline', default='345dde2')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    source = subprocess.check_output(['git', 'show', args.baseline + ':src/factorlab/research/external_validation/tier2_indicators.py'])
    frozen = types.ModuleType('frozen_tier2_indicators')
    exec(compile(source, 'frozen_tier2_indicators.py', 'exec'), frozen.__dict__)
    data = calibration(args.package)
    current = tier2_indicators.prepare
    tasks = [dict(data, model=model, seed=1729, horizon=252, fee_rate=.003,
                  slippage_bps=10., volume_cap_ratio=.0002, path_ids=range(args.paths))
             for model in MODELS]
    for account, indicator in (('native', 'array'), ('python', 'reference')):
        mc._worker_simulate_chunk(dict(tasks[0], path_ids=range(1),
                                       account_backend=account, indicator_backend=indicator))
    rows = []
    try:
        for repeat in range(args.repeats):
            reference = None
            order = ('baseline_native', 'unified_native', 'python_reference') if repeat % 2 == 0 else (
                'unified_native', 'baseline_native', 'python_reference')
            for mode in order:
                tier2_indicators.prepare = frozen.prepare if mode == 'baseline_native' else current
                account = 'python' if mode == 'python_reference' else 'native'
                indicator = 'reference' if mode == 'python_reference' else 'array'
                wall, cpu = perf_counter(), process_time()
                results = [mc._worker_simulate_chunk(dict(task, account_backend=account,
                                                         indicator_backend=indicator)) for task in tasks]
                row = dict(repeat=repeat, mode=mode, wall_seconds=perf_counter()-wall,
                           cpu_seconds=process_time()-cpu, paths=len(tasks)*args.paths)
                if reference is None:
                    reference = results
                else:
                    np.testing.assert_equal(results, reference)
                rows.append(row)
                print(json.dumps(row), flush=True)
    finally:
        tier2_indicators.prepare = current
    medians = {mode: statistics.median(r['wall_seconds'] for r in rows if r['mode'] == mode)
               for mode in ('baseline_native', 'unified_native', 'python_reference')}
    report = dict(baseline=args.baseline, python=sys.version, numerical_threads=1,
                  scope='SINGLE_WORKER_SIX_MODEL_REAL_CALIBRATION;NO_POOL_OR_STUDY_SCHEDULING',
                  exact_financial_equal=True, runs=rows, median_wall_seconds=medians,
                  unified_over_baseline=medians['unified_native']/medians['baseline_native'],
                  native_speedup=medians['python_reference']/medians['unified_native'])
    (args.output / 'measurements.json').write_text(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
