"""Real-input kernel benchmarks; profiling is separate from timing samples."""
from __future__ import annotations

import argparse
import cProfile
import json
import os
from pathlib import Path
import pickle
import platform
import pstats
import subprocess
import sys
from types import ModuleType
from time import perf_counter, process_time

for name in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[name] = '1'
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))

import numpy as np
import pandas as pd
import psutil

from benchmark_p12_03 import assert_equal, reference_module


def prepare(args):
    if args.workload == 'history':
        from factorlab.research.external_validation.config import WindowSpec
        from factorlab.research.external_validation.replay import (
            load_market_panel, build_signal_provider, FactorLabIndependentBacktester)
        window = WindowSpec(name='twenty', start='2006-11-20', end='2026-11-20',
            market_subdir='fixtures/history', benchmark_file='fixtures/history/long_benchmark.parquet',
            window_role='long_overlap', default_omit_sndk=False)
        market = load_market_panel(args.data, window)
        backtester, provider_factory = FactorLabIndependentBacktester, build_signal_provider
        if args.baseline_ref:
            for filename in ('v69_native', 'v179_v182_native'):
                name = f'factorlab.strategies.{filename}'
                frozen = ModuleType(name)
                frozen.__package__ = 'factorlab.strategies'
                sys.modules[name] = frozen
                source = subprocess.check_output(['git', 'show',
                    f'{args.baseline_ref}:src/factorlab/strategies/{filename}.py'], text=True, encoding='utf-8')
                exec(compile(source, f'{args.baseline_ref}/{filename}.py', 'exec'), frozen.__dict__)
            reference = reference_module(args.baseline_ref, 'replay')
            backtester, provider_factory = reference.FactorLabIndependentBacktester, reference.build_signal_provider
        def run():
            return {version: backtester().run(
                provider_factory(version, market, package_dir=args.data), market,
                window_name=window.name, start=window.start, end=window.end)
                for version in ('v69', 'v179', 'v182')}
        return run
    from factorlab.research.cross_sectional_data import load_public_panel, eligibility
    panel = load_public_panel(args.data)
    if args.workload == 'factors':
        from factorlab.research.cross_sectional_factors import factors, definitions
        config = json.loads((Path(__file__).resolve().parents[2] /
            'configs/research/p11_05_cross_sectional_frozen.json').read_text())
        settings = config['universe']
        allowed = eligibility(panel, **{key: settings[key] for key in (
            'min_history_hours', 'liquidity_hours', 'min_quote_volume', 'completeness_fraction', 'max_assets')})
        return lambda: factors(panel, allowed, definitions())
    from factorlab.research.multi_mechanism_signals import candidates, target_weights
    from factorlab.research.cross_sectional_data import settled_funding
    close = panel.field('close').loc['2024-01-01':'2024-12-31', ['BTCUSDT', 'ETHUSDT', 'BNBUSDT']]
    known, _ = settled_funding(panel, close.index)
    known = known.reindex(columns=close.columns)
    def run():
        return {item['id']: target_weights(close, item, known) for item in candidates()}
    return run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workload', choices=('history', 'factors', 'signals'), required=True)
    parser.add_argument('--data', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--compare', type=Path)
    parser.add_argument('--baseline-ref', help='Frozen replay revision, sharing unchanged signal dependencies')
    parser.add_argument('--repeats', type=int, default=3)
    parser.add_argument('--profile', action='store_true')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    started = perf_counter()
    run = prepare(args)
    preparation = perf_counter() - started
    report = dict(workload=args.workload, data=str(args.data), preparation_seconds=preparation,
        python=sys.version, platform=platform.platform(), numpy=np.__version__, pandas=pd.__version__,
        logical_cpus=psutil.cpu_count(), memory_bytes=psutil.virtual_memory().total,
        numerical_threads=1, profiled=args.profile, baseline_ref=args.baseline_ref, runs=[])
    if args.compare:
        metadata = json.loads((args.compare/'measurements.json').read_text(encoding='utf-8'))
        if metadata.get('baseline_ref'):
            reference_module(metadata['baseline_ref'], 'replay')
    for repeat in range(1 if args.profile else args.repeats):
        profile = cProfile.Profile() if args.profile else None
        psutil.cpu_percent()
        wall, cpu = perf_counter(), process_time()
        result = profile.runcall(run) if profile else run()
        row = dict(wall_seconds=perf_counter()-wall, cpu_seconds=process_time()-cpu,
            peak_process_rss_bytes=psutil.Process().memory_info().peak_wset,
            host_cpu_percent=psutil.cpu_percent())
        if args.compare:
            with (args.compare/'result.pickle').open('rb') as stream:
                assert_equal(result, pickle.load(stream))
            row['financial_results_exact'] = True
        if repeat == 0 and not args.compare:
            with (args.output/'result.pickle').open('wb') as stream:
                pickle.dump(result, stream, protocol=5)
        if profile:
            profile.dump_stats(str(args.output/'profile.pstats'))
            with (args.output/'profile.txt').open('w', encoding='utf-8') as stream:
                pstats.Stats(profile, stream=stream).strip_dirs().sort_stats('cumulative').print_stats(60)
        report['runs'].append(row)
        print(json.dumps(row), flush=True)
    report['task_wall_seconds'] = perf_counter()-started
    (args.output/'measurements.json').write_text(json.dumps(report, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
