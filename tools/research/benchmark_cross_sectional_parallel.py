"""Measured spawn scaling and full mapped-input equivalence on preserved paths."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'src'))
import numpy as np
import pandas as pd
import psutil

from factorlab.research.cross_sectional_data import eligibility, load_public_panel
from factorlab.research.cross_sectional_portfolios import construct_targets
from factorlab.research.cross_sectional_economic_data import prepare_execution_panel
from factorlab.research.cross_sectional_parallel import bounded_results, stage_inputs


def measure(done, rows):
    process = psutil.Process()
    psutil.cpu_percent(percpu=True)
    while not done.wait(1):
        family = [process]+process.children(recursive=True)
        samples = []
        for member in family:
            try:
                memory = member.memory_full_info()
                cpu = member.cpu_times()
                samples.append(dict(pid=member.pid, rss=memory.rss,
                    private=getattr(memory, 'private', None), uss=getattr(memory, 'uss', None),
                    cpu_seconds=cpu.user+cpu.system, threads=member.num_threads()))
            except psutil.NoSuchProcess:
                continue
        rows.append(dict(time=time.perf_counter(), cores=psutil.cpu_percent(percpu=True), processes=samples))


def run(args):
    args.output.mkdir(parents=True, exist_ok=False)
    definition = json.loads(args.config.read_text(encoding='utf-8'))
    panel = load_public_panel(args.data)
    bars, funding, rules, _ = prepare_execution_panel(panel, *definition['contract']['historical_scope'].split('/'))
    symbols = definition['eligible_symbols']
    mappings = [{s: source[s] for s in symbols} for source in (bars, funding, rules)]
    stage_inputs(args.output/'inputs', *mappings, definition)
    samples = json.loads((args.reference/'sample-manifest.json').read_text())
    target_root = args.output/'targets'
    target_root.mkdir()
    close = panel.field('close').reindex(columns=symbols)
    returns = close.pct_change(fill_method=None)
    volatility = returns.rolling(168, min_periods=168).std()
    settings = definition['contract']['universe']
    allowed = eligibility(panel, **{key: settings[key] for key in (
        'min_history_hours', 'liquidity_hours', 'min_quote_volume', 'completeness_fraction', 'max_assets')}).reindex_like(close)
    market = returns.where(allowed).mean(axis=1)
    beta = returns.rolling(720, min_periods=720).cov(market).div(market.rolling(720, min_periods=720).var(), axis=0)
    locks = json.loads((args.factor_root/'validation-locks.json').read_text())
    selected = {item['id']: item for item in locks[0]['factors']}
    candidates = {item['id']: item for item in definition['candidates']}
    for offset, sample in enumerate(samples):
        target = pd.read_parquet(args.reference/f'sample-{offset:02d}'/'targets.parquet')
        factor = selected[sample['signal']]
        scores = pd.read_parquet(args.factor_root/'scores'/(factor['score']+'.parquet')).reindex(columns=symbols)*factor['direction']
        optimized = construct_targets(scores, volatility.reindex(scores.index), beta.reindex(scores.index),
                                      **candidates[sample['candidate']]['parameters'])
        pd.testing.assert_frame_equal(target, optimized, check_exact=True)
        np.save(target_root/f'{offset}.npy', optimized.to_numpy(), allow_pickle=False)
    np.save(target_root/'index.npy', target.index.asi8, allow_pickle=False)
    locks = json.loads((args.factor_root/'validation-locks.json').read_text())
    case = next(item for item in definition['contract']['cost_cases'] if item['id'] == 'base')
    common = dict(input_root=str((args.output/'inputs').resolve()),
        target_root=str(target_root.resolve()), window=locks[0]['fold']['validation'], case=case)
    # Compare complete mapped-input execution evidence before worker scaling.
    tasks = [dict(common, target_key=str(i), capture=str((args.output/f'equivalence-{i:02d}').resolve()))
             for i in range(len(samples))]
    for task, outcome in bounded_results(tasks, 1):
        offset = int(task['target_key'])
        before, after = args.reference/f'sample-{offset:02d}', Path(task['capture'])
        for name in ('targets.parquet', 'snapshots.parquet'):
            pd.testing.assert_frame_equal(pd.read_parquet(before/name), pd.read_parquet(after/name), check_exact=True)
        for name in ('fills.csv', 'daily.csv'):
            pd.testing.assert_frame_equal(pd.read_csv(before/name), pd.read_csv(after/name), check_exact=True)
        for name in ('terminal.json', 'attribution.json', 'audit.json', 'summary.json'):
            if json.loads((before/name).read_text()) != json.loads((after/name).read_text()):
                raise ValueError(f'mapped replay changed {name} sample {offset}')
    print(json.dumps(dict(full_trajectory_equivalence=True, samples=len(samples))), flush=True)
    reports = []
    for workers in [1, 4, 8, 12, 16]:
        tasks = [dict(common, target_key=str(i % len(samples))) for i in range(args.paths)]
        rows, finished = [], threading.Event()
        sampler = threading.Thread(target=measure, args=(finished, rows), daemon=True)
        sampler.start()
        started = time.perf_counter()
        results = list(bounded_results(tasks, workers))
        elapsed = time.perf_counter()-started
        for task, outcome in results:
            expected = json.loads((args.reference/f'sample-{int(task["target_key"]):02d}'/'summary.json').read_text())
            if outcome['summary'] != expected:
                raise ValueError('summary-only replay changed financial results')
        finished.set()
        sampler.join()
        gpu = subprocess.run(['nvidia-smi', '--query-gpu=utilization.gpu,memory.used', '--format=csv,noheader'],
                             capture_output=True, text=True)
        report = dict(workers=workers, paths=len(tasks), elapsed_seconds=elapsed,
            paths_per_minute=len(tasks)*60/elapsed, resource_samples=rows,
            timings=[result['timing'] for _, result in results], gpu=gpu.stdout.strip())
        reports.append(report)
        (args.output/f'workers-{workers}.json').write_text(json.dumps(report, indent=2))
        print(json.dumps({key: report[key] for key in ('workers', 'paths', 'elapsed_seconds', 'paths_per_minute')}), flush=True)
    best = max(reports, key=lambda row: row['paths_per_minute'])
    summary = dict(full_trajectory_equivalence=True, best_workers=best['workers'],
        account_throughput_speedup=best['paths_per_minute']/reports[0]['paths_per_minute'],
        reports=[{key: row[key] for key in ('workers', 'paths', 'elapsed_seconds', 'paths_per_minute')} for row in reports])
    (args.output/'summary.json').write_text(json.dumps(summary, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('data', 'config', 'factor-root', 'reference', 'output'):
        parser.add_argument('--'+name, type=Path, required=True)
    parser.add_argument('--paths', type=int, default=48)
    run(parser.parse_args())
