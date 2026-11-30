"""Complete real-input Tier-2 study differential with a thread-controlled baseline."""
from __future__ import annotations

import argparse
from dataclasses import replace
import json
import os
from pathlib import Path
import sys
from time import perf_counter

for key in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[key] = '1'
sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'src'))

import numpy as np
from benchmark_p12_03 import reference_module
from factorlab.compute.parallel import create_process_pool
from factorlab.research.external_validation.config import ExternalValidationConfig, WindowSpec
from factorlab.research.external_validation.replay import load_market_panel
from factorlab.research.external_validation import monte_carlo as mc

BASELINE = '433cd82900689424b43b44fca2cd8dc4dcdc123a'


def frozen_worker(task):
    return reference_module(BASELINE, 'monte_carlo')._worker_simulate_chunk(task)


class FrozenPool:
    """Keep frozen functions importable under Windows spawn without changing their code."""
    def __init__(self, max_workers):
        self.pool = create_process_pool(max_workers)
    def __enter__(self):
        return self
    def __exit__(self, *args):
        self.pool.shutdown()
    def map(self, function, tasks):
        return self.pool.map(frozen_worker, tasks)


def financial(value):
    """Exclude resource/timing telemetry while retaining every financial field."""
    if isinstance(value, dict):
        return {key: financial(v) for key, v in value.items()
                if key != 'resources' and not key.endswith('seconds')}
    if isinstance(value, list):
        return [financial(v) for v in value]
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--package', type=Path, required=True)
    parser.add_argument('--workers', type=int, default=20)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    window = WindowSpec('twenty', '2006-11-20', '2026-11-20', 'fixtures/history',
                        'fixtures/history/long_benchmark.parquet', 'long_overlap', False)
    market = load_market_panel(args.package, window)
    windows = {name: mc.prepare_calibration_dataset(market, start=start, end=window.end, include_sndk=False)
               for name, start in [('history_20y', '2006-11-20'), ('history_10y', '2016-11-20'),
                                   ('target_4y', '2022-11-20')]}
    default = ExternalValidationConfig()
    config = replace(default, monte_carlo=replace(default.monte_carlo,
        tier2_path_scales=(64, 128), tier2_max_scale=256, seeds=(1729, 2718),
        max_workers=args.workers))
    baseline = reference_module(BASELINE, 'monte_carlo')
    baseline.ProcessPoolExecutor = FrozenPool
    reports, results = [], []
    for mode, module in [('baseline', baseline), ('mapped', mc)]:
        started = perf_counter()
        result = module.run_tier2_dynamic_strategy_mc(config, windows)
        elapsed = perf_counter()-started
        started = perf_counter()
        (args.output/(mode+'.json')).write_text(json.dumps(result, indent=2), encoding='utf-8')
        row = dict(mode=mode, wall_seconds=elapsed, output_seconds=perf_counter()-started,
                   resources=result['resources'])
        reports.append(row)
        results.append(result)
        print(json.dumps(row), flush=True)
    np.testing.assert_equal(financial(results[0]), financial(results[1]))
    (args.output/'measurements.json').write_text(json.dumps(dict(runs=reports,
        financial_results_exact=True, config=config.to_dict()), indent=2), encoding='utf-8')
    print('complete_study_financial_results_exact=true', flush=True)


if __name__ == '__main__':
    main()
