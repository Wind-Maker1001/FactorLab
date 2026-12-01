"""Real-data end-to-end feature reuse timings, separate from provider download."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import pickle
import platform
import subprocess
import sys
from time import perf_counter, process_time

for name in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[name] = '1'
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np
import pandas as pd
import psutil

from benchmark_p12_03 import assert_equal
from factorlab.research.cross_sectional_data import (
    load_public_panel, eligibility, settled_funding, ResearchPreparation, PreparedMarketPanel,
)
from factorlab.research.cross_sectional_factors import definitions, factors
from factorlab.research.feature_cache import FeatureCache
from factorlab.research.multi_mechanism_signals import candidates, target_weights, target_weights_batch


def run(args, version, cache_root, workload, *, preparation=None):
    wall, cpu = perf_counter(), process_time()
    stages = {}
    started = perf_counter()
    panel = load_public_panel(args.data, version=version, preparation=preparation)
    stages['load_seconds'] = perf_counter() - started
    started = perf_counter()
    if preparation is not None:
        panel = PreparedMarketPanel(panel, ('close', 'volume', 'quote_volume', 'high', 'low'))
    close = panel.field('close')
    if workload != 'factors':
        if args.signal_assets:
            close = close.reindex(columns=args.signal_assets)
        if args.signal_start:
            close = close.loc[close.index >= pd.Timestamp(args.signal_start)]
        if args.signal_end:
            close = close.loc[close.index < pd.Timestamp(args.signal_end)]
    if workload == 'factors':
        allowed = eligibility(panel, **args.eligibility)
    else:
        if close.isna().any().any():
            raise ValueError('signal benchmark requires complete common observed history; select an explicit dataset')
        known, _ = settled_funding(panel, close.index)
        known = known.reindex_like(close)
    stages['clean_align_seconds'] = perf_counter() - started
    cache = FeatureCache(cache_root, dataset_version=panel.data_version['version_id'],
                         context=panel.source_identity) if cache_root else None
    started = perf_counter()
    if workload == 'factors':
        result = factors(panel, allowed, definitions(), cache=cache)
    elif workload == 'single':
        selected = candidates()[0]
        result = {selected['id']: target_weights(close, selected, known, cache=cache)}
    elif cache is None:
        result = {c['id']: target_weights(close, c, known) for c in candidates()}
    else:
        result = target_weights_batch(close, candidates(), known, cache=cache)
    stages['feature_compute_and_storage_seconds'] = perf_counter() - started
    row = dict(wall_seconds=perf_counter()-wall, cpu_seconds=process_time()-cpu,
               stages=stages, dataset_version=panel.data_version['version_id'],
               assets=list(close.columns), rows=len(close),
               first=close.index[0].isoformat(), last=close.index[-1].isoformat(),
               input_change_kind=panel.data_version['change_kind'],
               statistics=dict(cache.stats) if cache else {},
               source_preparation=dict(preparation.stats) if preparation else {},
               events=cache.events if cache else [],
               peak_process_rss_bytes=getattr(psutil.Process().memory_info(), 'peak_wset', psutil.Process().memory_info().rss))
    return result, row


def compare(actual, expected, *, incremental=False):
    if not incremental:
        assert_equal(actual, expected)
    else:
        assert actual.keys() == expected.keys()
        for key in actual:
            pd.testing.assert_frame_equal(actual[key], expected[key], rtol=1e-10, atol=1e-12)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, required=True)
    parser.add_argument('--version')
    parser.add_argument('--parent-version')
    parser.add_argument('--cache', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--workloads', nargs='+', choices=['factors', 'single', 'shared'], default=['factors', 'single', 'shared'])
    parser.add_argument('--eligibility-config', type=Path)
    parser.add_argument('--signal-assets', nargs='+', help='Explicit common observed signal universe')
    parser.add_argument('--signal-start', help='Inclusive aware signal timestamp')
    parser.add_argument('--signal-end', help='Exclusive aware signal timestamp')
    parser.add_argument('--repeats', type=int, default=3)
    parser.add_argument('--shared-load', required=True, help='Observed competing workload during this timing window')
    parser.add_argument('--reuse-source', action='store_true', help='Share verified source partitions within this benchmark process')
    parser.add_argument('--fresh-child', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.eligibility_config:
        settings = json.loads(args.eligibility_config.read_text())['universe']
        args.eligibility = {k: settings[k] for k in ('min_history_hours', 'liquidity_hours',
            'min_quote_volume', 'completeness_fraction', 'max_assets')}
    else:
        args.eligibility = dict(min_history_hours=24, liquidity_hours=24, min_quote_volume=0,
                                completeness_fraction=1, max_assets=50)
    preparation = ResearchPreparation() if args.reuse_source else None
    if args.fresh_child:
        result, row = run(args, args.version, args.cache, args.workloads[0], preparation=preparation)
        with (args.output / 'reference.pickle').open('rb') as stream:
            compare(result, pickle.load(stream))
        (args.output / 'fresh-process.json').write_text(json.dumps(row, indent=2))
        return
    args.output.mkdir(parents=True, exist_ok=False)
    args.cache.mkdir(parents=True, exist_ok=False)
    report = dict(schema_version=1, python=sys.version, platform=platform.platform(),
                  pandas=pd.__version__, numpy=np.__version__, numerical_threads=1,
                  shared_load=args.shared_load, eligibility=args.eligibility, reuse_source=args.reuse_source,
                  timing='LOAD_ALIGN_IDENTITY_COMPUTE_AND_CACHE_IO;NETWORK_EXCLUDED',
                  incremental_tolerance=dict(rtol=1e-10, atol=1e-12), runs=[])
    for workload in args.workloads:
        for repeat in range(args.repeats):
            root = args.cache / f'{workload}-{repeat}'
            baseline, row = run(args, args.version, None, workload, preparation=preparation)
            report['runs'].append(dict(workload=workload, repeat=repeat, mode='uncached', **row))
            for mode in ('cold', 'hot'):
                actual, row = run(args, args.version, root, workload, preparation=preparation)
                compare(actual, baseline)
                report['runs'].append(dict(workload=workload, repeat=repeat, mode=mode, exact_equal=True, **row))
            if repeat == 0:
                child_root = args.output / workload
                child_root.mkdir()
                with (child_root / 'reference.pickle').open('wb') as stream:
                    pickle.dump(baseline, stream, protocol=5)
                command = [sys.executable, '-I', str(Path(__file__).resolve()), '--fresh-child',
                    '--data', str(args.data), '--cache', str(root), '--output', str(child_root),
                    '--workloads', workload, '--shared-load', args.shared_load]
                if args.reuse_source:
                    command += ['--reuse-source']
                if args.version:
                    command += ['--version', args.version]
                if args.eligibility_config:
                    command += ['--eligibility-config', str(args.eligibility_config)]
                if args.signal_assets:
                    command += ['--signal-assets', *args.signal_assets]
                if args.signal_start:
                    command += ['--signal-start', args.signal_start]
                if args.signal_end:
                    command += ['--signal-end', args.signal_end]
                subprocess.run(command, check=True)
                fresh = json.loads((child_root / 'fresh-process.json').read_text())
                report['runs'].append(dict(workload=workload, repeat=repeat, mode='fresh_process_hot', exact_equal=True, **fresh))
            if args.parent_version:
                incremental_root = args.cache / f'{workload}-incremental-{repeat}'
                run(args, args.parent_version, incremental_root, workload, preparation=preparation)
                actual, row = run(args, args.version, incremental_root, workload, preparation=preparation)
                compare(actual, baseline, incremental=True)
                report['runs'].append(dict(workload=workload, repeat=repeat, mode='incremental', tolerance_equal=True, **row))
    report['cache_disk_bytes'] = sum(p.stat().st_size for p in args.cache.rglob('*') if p.is_file())
    report['maintenance'] = 'Immutable generations retained; deletion is explicit at experiment/cache-root granularity.'
    (args.output / 'measurements.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(dict(output=str(args.output), samples=len(report['runs']), cache_disk_bytes=report['cache_disk_bytes'])), flush=True)


if __name__ == '__main__':
    main()
