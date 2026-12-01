"""Six-model Tier-2 study against an explicit source tree and retained inputs."""
from __future__ import annotations

import argparse
from dataclasses import replace
import json
import os
from pathlib import Path
import sys
import threading
from time import perf_counter

for name in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[name] = '1'


def financial(value):
    if isinstance(value, dict):
        return {k: financial(v) for k, v in value.items()
                if k != 'resources' and not k.endswith('seconds')}
    if isinstance(value, list):
        return [financial(v) for v in value]
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument('--package', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--workers', type=int, default=20)
    parser.add_argument('--reduced', action='store_true')
    parser.add_argument('--compare', type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    # Spawn imports this module again; the source choice must also be inherited.
    os.environ['PYTHONPATH'] = str(args.source / 'src')
    sys.path.insert(0, str(args.source / 'src'))
    sys.path.insert(0, str(args.source / 'tools/research'))
    import numpy as np
    from benchmark_p13_01 import sample_family
    from factorlab.research.external_validation.config import ExternalValidationConfig, WindowSpec
    from factorlab.research.external_validation.replay import load_market_panel
    from factorlab.research.external_validation import monte_carlo as mc

    window = WindowSpec('twenty', '2006-11-20', '2026-11-20', 'fixtures/history',
                        'fixtures/history/long_benchmark.parquet', 'long_overlap', False)
    started = perf_counter()
    market = load_market_panel(args.package, window)
    windows = {name: mc.prepare_calibration_dataset(market, start=start, end=window.end, include_sndk=False)
               for name, start in [('history_20y', '2006-11-20'), ('history_10y', '2016-11-20'),
                                   ('target_4y', '2022-11-20')]}
    preparation = perf_counter()-started
    default = ExternalValidationConfig()
    settings = dict(max_workers=args.workers)
    if args.reduced:
        settings.update(tier2_path_scales=(64, 128), tier2_max_scale=256, seeds=(1729, 2718))
    config = replace(default, monte_carlo=replace(default.monte_carlo, **settings))
    samples, done = [], threading.Event()
    sampler = threading.Thread(target=sample_family, args=(done, samples), daemon=True)
    sampler.start()
    started = perf_counter()
    try:
        result = mc.run_tier2_dynamic_strategy_mc(config, windows)
        elapsed = perf_counter()-started
    finally:
        done.set()
        sampler.join()
        (args.output/'resources.json').write_text(json.dumps(samples), encoding='utf-8')
    (args.output/'study.json').write_text(json.dumps(result), encoding='utf-8')
    report = dict(source=str(args.source), python=sys.version, reduced=args.reduced,
                  preparation_seconds=preparation, wall_seconds=elapsed,
                  config=config.to_dict(), resources=result['resources'])
    if args.compare:
        expected = json.loads((args.compare/'study.json').read_text(encoding='utf-8'))
        np.testing.assert_equal(financial(result), financial(expected))
        report['financial_results_exact'] = True
    (args.output/'measurements.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report), flush=True)


if __name__ == '__main__':
    main()
