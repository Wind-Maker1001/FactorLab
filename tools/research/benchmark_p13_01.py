"""Sustained Tier-2 pool measurements on retained historical calibration inputs."""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
import json
import math
from multiprocessing import get_context
import os
from pathlib import Path
import pickle
import sys
import threading
from time import perf_counter, process_time

for name in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[name] = '1'
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))

import numpy as np
import psutil
from factorlab.research.external_validation import monte_carlo as mc
from factorlab.research.external_validation.config import WindowSpec


def worker(task):
    from factorlab.compute.parallel import inspect_threadpools
    from benchmark_p12_03 import reference_module
    baseline = reference_module(task['baseline_ref'], 'monte_carlo')
    pools = inspect_threadpools()
    start, cpu = perf_counter(), process_time()
    result = baseline._worker_simulate_chunk(task)
    return result, dict(pid=os.getpid(), compute_seconds=perf_counter()-start,
                        cpu_seconds=process_time()-cpu, threadpools=pools)


def sample_family(done, rows):
    parent = psutil.Process()
    psutil.cpu_percent()
    while not done.wait(.2):
        processes = []
        for process in [parent, *parent.children(recursive=True)]:
            try:
                memory = process.memory_full_info()
                cpu = process.cpu_times()
                processes.append(dict(pid=process.pid, rss=memory.rss,
                    private_commit=memory.private, private_resident=memory.uss,
                    shareable_resident=memory.rss-memory.uss,
                    cpu_seconds=cpu.user+cpu.system))
            except psutil.NoSuchProcess:
                continue
            except psutil.AccessDenied:
                processes.append(dict(pid=process.pid, sampling_error='AccessDenied'))
        rows.append(dict(time=perf_counter(), host_cpu_percent=psutil.cpu_percent(), processes=processes))


def calibration(package):
    from factorlab.research.external_validation.replay import load_market_panel
    window = WindowSpec(name='twenty', start='2006-11-20', end='2026-11-20',
        market_subdir='fixtures/history', benchmark_file='fixtures/history/long_benchmark.parquet',
        window_role='long_overlap', default_omit_sndk=False)
    market = load_market_panel(package, window)
    calib = mc.prepare_calibration_dataset(market, start=window.start, end=window.end, include_sndk=False)
    return dict(params=mc._fit_joint_model_params(calib),
        warmup_close=calib['warmup_close'], warmup_open=calib['warmup_open'],
        warmup_vol=calib['warmup_vol'], warmup_sp=calib['warmup_sp'],
        vol_medians=np.array([calib['vol_median'][s] for s in market.tickers]),
        include_sndk=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--workers', type=int, nargs='+', default=[1, 4, 8, 12, 16, 20, 28])
    parser.add_argument('--paths', type=int, default=1024)
    parser.add_argument('--repeats', type=int, default=2)
    parser.add_argument('--baseline-ref', default='433cd82900689424b43b44fca2cd8dc4dcdc123a')
    parser.add_argument('--mode', choices=['baseline', 'mapped'], default='baseline')
    parser.add_argument('--limit-baseline', action='store_true', help='Isolate data/scheduling benefits from runtime BLAS limits')
    parser.add_argument('--chunk', type=int, help='Override baseline two-wave chunk sizing')
    parser.add_argument('--models', nargs='+', default=['sync_mbb'])
    parser.add_argument('--compare', type=Path)
    parser.add_argument('--cpu-affinity', type=int, nargs='+', help='Restrict this benchmark process and inherited worker affinity')
    args = parser.parse_args()
    if args.cpu_affinity:
        psutil.Process().cpu_affinity(args.cpu_affinity)
    args.output.mkdir(parents=True, exist_ok=False)
    start = perf_counter()
    data = calibration(args.package)
    report = dict(mode=args.mode, limit_baseline=args.limit_baseline, chunk=args.chunk,
        cpu_affinity=psutil.Process().cpu_affinity(),
        paths=args.paths, preparation_seconds=perf_counter()-start,
        package=str(args.package), models=args.models, runs=[], python=sys.version,
        memory_definitions=dict(private_commit='Windows PrivateUsage (commit, not residency)',
            private_resident='QueryWorkingSet private resident pages (USS)',
            shareable_resident='RSS minus USS, includes shared pages also counted in other processes',
            family_rss='sum of working sets; NOT deduplicated physical memory'))
    for workers in args.workers:
        samples, done = [], threading.Event()
        sampler = threading.Thread(target=sample_family, args=(done, samples), daemon=True)
        sampler.start()
        start = perf_counter()
        if args.mode == 'baseline':
            from factorlab.compute.parallel import create_process_pool
            pool = (create_process_pool(workers) if args.limit_baseline else
                    ProcessPoolExecutor(max_workers=workers, mp_context=get_context('spawn')))
            study = None
        else:
            from factorlab.research.external_validation.tier2_parallel import Tier2StudyPool
            study = Tier2StudyPool(workers, {'primary': data})
            pool = study.__enter__()
        create_seconds = perf_counter()-start
        try:
            for repeat in range(args.repeats):
                for model in args.models:
                    seed = 1729 + (repeat if len(args.models) > 1 else 0)
                    chunk = args.chunk or max(8, math.ceil(args.paths/(workers*2)))
                    task = dict(data, baseline_ref=args.baseline_ref, model=model, seed=seed, horizon=252,
                        fee_rate=.001, slippage_bps=0., volume_cap_ratio=.001)
                    start = perf_counter()
                    tasks = [dict(task, path_ids=list(range(i, min(i+chunk, args.paths))))
                             for i in range(0, args.paths, chunk)]
                    payload = [pickle.dumps(t, protocol=5) for t in tasks]
                    serialization_seconds = perf_counter()-start
                    start = perf_counter()
                    if study is None:
                        chunks = list(pool.map(worker, tasks))
                        result = [row for values, _ in chunks for row in values]
                        timings = [timing for _, timing in chunks]
                    else:
                        result = study.run('primary', model, args.paths, seed, horizon=252,
                            chunk_size=args.chunk)
                        timings = study.last_timings
                    elapsed = perf_counter()-start
                    row = dict(workers=workers, repeat=repeat, model=model, seed=seed,
                        cold=repeat == 0 and model == args.models[0], pool_create_seconds=create_seconds,
                        elapsed_seconds=elapsed, paths_per_second=args.paths/elapsed,
                        baseline_payload_bytes=sum(map(len, payload)),
                        baseline_serialization_seconds=serialization_seconds, timings=timings)
                    if study is not None:
                        row['submitted_payload_bytes'] = sum(len(pickle.dumps(t, protocol=5)) for t in study.last_tasks)
                    report['runs'].append(row)
                    start = perf_counter()
                    filename = f'w{workers}-r{repeat}-{model}.json'
                    (args.output/filename).write_text(json.dumps(result), encoding='utf-8')
                    row['output_seconds'] = perf_counter()-start
                    row['complete_seconds'] = elapsed + row['output_seconds'] + (create_seconds if row['cold'] else 0)
                    if args.compare:
                        expected = json.loads((args.compare/filename).read_text(encoding='utf-8'))
                        np.testing.assert_equal(result, expected)
                        row['financial_results_exact'] = True
                    print(json.dumps({k:v for k,v in row.items() if k != 'timings'}), flush=True)
                    (args.output/'measurements.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
        finally:
            if study is None:
                pool.shutdown()
            else:
                study.__exit__(None, None, None)
            done.set()
            sampler.join()
        (args.output/f'resources-{workers}.json').write_text(json.dumps(samples), encoding='utf-8')
    (args.output/'measurements.json').write_text(json.dumps(report, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
