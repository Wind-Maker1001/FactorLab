"""Reproducible numerical-kernel workloads with separate profiling and timing."""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
from multiprocessing import get_context
import pickle
import threading
import cProfile
from dataclasses import fields, is_dataclass
import json
import subprocess
import os
from pathlib import Path
import platform
import pstats
import sys
from time import perf_counter, process_time

for name in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[name] = '1'
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))

import numpy as np
import pandas as pd
import psutil

from factorlab.research.external_validation.config import WindowSpec
from factorlab.research.external_validation.replay import (
    NativeV69SignalAdapter, load_market_panel,
)
from factorlab.research.external_validation.monte_carlo import (
    _fit_joint_model_params, prepare_calibration_dataset,
)


@lru_cache(maxsize=None)
def reference_module(ref, filename):
    """Load the frozen kernel revision while sharing unchanged dependencies."""
    from types import ModuleType
    name = 'factorlab.research.external_validation._p12_' + filename
    module = ModuleType(name)
    module.__package__ = 'factorlab.research.external_validation'
    sys.modules[name] = module
    source = subprocess.check_output(['git', 'show',
        f'{ref}:src/factorlab/research/external_validation/{filename}.py'], text=True, encoding='utf-8')
    exec(compile(source, f'{ref}/{filename}.py', 'exec'), module.__dict__)
    return module


def tier2_worker(task):
    import factorlab.research.external_validation.monte_carlo as mc
    if task.get('baseline_ref'):
        mc = reference_module(task['baseline_ref'], 'monte_carlo')
    return mc._worker_simulate_chunk(task)


def sample_family(done, samples):
    parent = psutil.Process()
    while not done.wait(.05):
        rss, cpu = 0, 0.
        for process in [parent, *parent.children(recursive=True)]:
            try:
                rss += process.memory_info().rss
                times = process.cpu_times()
                cpu += times.user + times.system
            except psutil.NoSuchProcess:
                continue
        samples.append((rss, cpu, psutil.cpu_percent()))


def prepare(args):
    import factorlab.research.external_validation.monte_carlo as mc
    import factorlab.research.external_validation.replay as replay
    if args.baseline_ref:
        mc = reference_module(args.baseline_ref, 'monte_carlo')
        replay = reference_module(args.baseline_ref, 'replay')
    if args.workload == 'grid':
        from decimal import Decimal
        from factorlab.research.grid_simulation import BatchGridConfig, freeze_prices, simulate
        from factorlab.strategies.grid import GridConfig
        from factorlab.strategies.grid_execution import GridRules
        definition = json.loads((Path(__file__).resolve().parents[2] / 'configs/mc05_grid_tail.json').read_text())
        data = definition['dataset']
        rng = np.random.default_rng(1729)
        increments = rng.normal(data['drift'] - .5 * data['volatility'] ** 2,
                                data['volatility'], (args.paths, 168))
        prices = freeze_prices(data['initial_price'] * np.exp(np.column_stack(
            (np.zeros(args.paths), increments.cumsum(axis=1)))))
        configs = [BatchGridConfig(GridConfig(**{**definition['grid'], 'levels': levels}),
            GridRules(**{k: Decimal(v) for k, v in definition['rules'].items()}),
            capacity=Decimal(definition['capacity'])) for levels in (4, 8, 16)]
        simulate(prices[:1], configs[0], backend='cpu')
        return lambda: [simulate(prices, config, backend='cpu').terminal.tolist() for config in configs]
    window = WindowSpec(name='twenty', start='2006-11-20', end='2026-11-20',
                        market_subdir='fixtures/history',
                        benchmark_file='fixtures/history/long_benchmark.parquet',
                        window_role='long_overlap', default_omit_sndk=False)
    market = load_market_panel(args.package, window)
    if args.workload == 'p11':
        import factorlab.research.multi_mechanism_execution as execution
        if args.baseline_ref:
            from types import ModuleType
            module = ModuleType('_p12_p11_reference')
            source = subprocess.check_output(['git', 'show',
                f'{args.baseline_ref}:src/factorlab/research/multi_mechanism_execution.py'], text=True, encoding='utf-8')
            exec(compile(source, 'reference/multi_mechanism_execution.py', 'exec'), module.__dict__)
            execution = module
        dates = market.close.index[-1008:]
        symbols = [s for s in market.tickers if s != 'SNDK']
        bars = {s: pd.DataFrame({'open': market.opening[s], 'high': market.high[s],
            'low': market.low[s], 'close': market.close[s], 'volume': market.volume[s]}).loc[dates] for s in symbols}
        scores = market.close[symbols].pct_change(28, fill_method=None).loc[dates]
        weights = scores.rank(axis=1, ascending=False, method='first').le(4).astype(float) * .2
        weights = weights.iloc[::5]
        rules = {s: dict(stepSize='.01', minQty='.01', minNotional='1', tickSize='.01') for s in symbols}
        return lambda: execution.replay(bars, weights, {}, rules, dates[0], dates[-1],
                                        capture_details=True)
    if args.workload == 'history':
        def run():
            provider = NativeV69SignalAdapter(market.close, market.volume, market.opening)
            return replay.FactorLabIndependentBacktester().run(provider, market,
                window_name=window.name, start=window.start, end=window.end)
        return run
    calib = prepare_calibration_dataset(market, start=window.start, end=window.end,
                                        include_sndk=args.include_sndk)
    task = dict(model=args.model, params=_fit_joint_model_params(calib),
        seed=1729, path_ids=list(range(args.paths)), horizon=252,
        warmup_close=calib['warmup_close'], warmup_open=calib['warmup_open'],
        warmup_vol=calib['warmup_vol'], warmup_sp=calib['warmup_sp'],
        vol_medians=np.array([calib['vol_median'][s] for s in market.tickers]),
        include_sndk=args.include_sndk, fee_rate=.001, slippage_bps=0., volume_cap_ratio=.001)
    task['baseline_ref'] = args.baseline_ref
    if not args.workers:
        return lambda: mc._worker_simulate_chunk(task)
    tasks = [{**task, 'path_ids': task['path_ids'][i:i+8]} for i in range(0, args.paths, 8)]
    def run_parallel():
        with ProcessPoolExecutor(max_workers=args.workers, mp_context=get_context('spawn')) as pool:
            return [row for chunk in pool.map(tier2_worker, tasks) for row in chunk]
    return run_parallel


def assert_equal(actual, expected):
    if isinstance(actual, pd.DataFrame):
        pd.testing.assert_frame_equal(actual, expected, check_exact=True)
    elif isinstance(actual, pd.Series):
        pd.testing.assert_series_equal(actual, expected, check_exact=True)
    elif is_dataclass(actual):
        for field in fields(actual):
            assert_equal(getattr(actual, field.name), getattr(expected, field.name))
    elif isinstance(actual, dict):
        assert actual.keys() == expected.keys()
        for key in actual:
            assert_equal(actual[key], expected[key])
    elif isinstance(actual, list):
        assert len(actual) == len(expected)
        for a, b in zip(actual, expected):
            assert_equal(a, b)
    else:
        np.testing.assert_equal(actual, expected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--workload', choices=('history', 'tier2', 'p11', 'grid'), required=True)
    parser.add_argument('--paths', type=int, default=8)
    parser.add_argument('--workers', type=int, default=0, help='0: in-process; positive: spawn pool')
    parser.add_argument('--model', choices=('sync_mbb', 'corr_gbm', 'student_t_garch', 'regime_cond_bootstrap'), default='sync_mbb')
    parser.add_argument('--include-sndk', action='store_true')
    parser.add_argument('--baseline-ref', help='Git revision of the reference numerical kernels')
    parser.add_argument('--profile', action='store_true')
    parser.add_argument('--repeats', type=int, default=3)
    parser.add_argument('--compare', type=Path, help='Prior result directory for exact financial comparison')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    started = perf_counter()
    run = prepare(args)
    report = dict(workload=args.workload, package=str(args.package), seed=1729,
        baseline_ref=args.baseline_ref, workers=args.workers, model=args.model,
        include_sndk=args.include_sndk, sample_interval_seconds=.05,
        paths=args.paths, preparation_seconds=perf_counter()-started,
        python=sys.version, platform=platform.platform(), numpy=np.__version__,
        pandas=pd.__version__, cpu_count=psutil.cpu_count(), memory=psutil.virtual_memory()._asdict(),
        profiled=args.profile, runs=[])
    for repeat in range(1 if args.profile else args.repeats):
        profile = cProfile.Profile() if args.profile else None
        done, samples = threading.Event(), []
        sampler = None if args.profile else threading.Thread(
            target=sample_family, args=(done, samples), daemon=True)
        if sampler is not None:
            sampler.start()
        wall, cpu = perf_counter(), process_time()
        try:
            result = profile.runcall(run) if profile else run()
        finally:
            done.set()
            if sampler is not None:
                sampler.join()
        memory = psutil.Process().memory_info()
        row = dict(wall_seconds=perf_counter()-wall, cpu_seconds=process_time()-cpu,
                   rss_bytes=memory.rss, peak_process_rss_bytes=getattr(memory, 'peak_wset', None))
        row['sampled_family_peak_rss_bytes'] = max((s[0] for s in samples), default=memory.rss)
        row['host_cpu_percent_range'] = [min((s[2] for s in samples), default=0),
                                         max((s[2] for s in samples), default=0)]
        report['runs'].append(row)
        if args.workload == 'tier2':
            (args.output/f'result-{repeat}.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
        else:
            with (args.output/f'result-{repeat}.pickle').open('wb') as stream:
                pickle.dump(result, stream, protocol=5)
        if args.compare:
            if args.workload == 'tier2':
                expected = json.loads((args.compare / f'result-{repeat}.json').read_text())
            else:
                metadata = json.loads((args.compare / 'measurements.json').read_text())
                if metadata.get('baseline_ref'):
                    reference_module(metadata['baseline_ref'], 'replay')
                with (args.compare / f'result-{repeat}.pickle').open('rb') as stream:
                    expected = pickle.load(stream)
            assert_equal(result, expected)
            row['financial_results_exact'] = True
        if profile:
            profile.dump_stats(str(args.output/'profile.pstats'))
            with (args.output/'profile.txt').open('w', encoding='utf-8') as stream:
                pstats.Stats(profile, stream=stream).strip_dirs().sort_stats('cumulative').print_stats(65)
        print(json.dumps(row), flush=True)
    (args.output/'measurements.json').write_text(json.dumps(report, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
