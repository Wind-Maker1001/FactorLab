"""Output-retention measurements over existing real-input research engines.

Each invocation is one fresh-process sample. Allocation tracking is a separate run.
The account workload uses historical equities with engineering execution rules,
not the unavailable original normalized P11 factor/funding dataset.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, is_dataclass
import json
import os
from pathlib import Path
import pickle
import platform
import subprocess
import sys
from time import perf_counter, process_time
import tracemalloc

for name in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[name] = '1'
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))

import numpy as np
import pandas as pd
import psutil

from factorlab.research.external_validation.config import WindowSpec
from factorlab.research.external_validation.replay import load_market_panel


def serializable(value):
    if is_dataclass(value):
        return asdict(value)
    if isinstance(value, (np.integer, np.floating)):
        return value.item()
    if isinstance(value, np.ndarray):
        return value.tolist()
    return str(value)


def account_runs(market, accounts, level):
    from factorlab.research.multi_mechanism_execution import replay
    dates = market.close.index[-1008:]
    symbols = [s for s in market.tickers if s != 'SNDK']
    bars = {s: pd.DataFrame({'open': market.opening[s], 'high': market.high[s],
        'low': market.low[s], 'close': market.close[s], 'volume': market.volume[s]}).loc[dates]
        for s in symbols}
    scores = market.close[symbols].pct_change(28, fill_method=None).loc[dates]
    rank = scores.rank(axis=1, ascending=False, method='first')
    rules = {s: dict(stepSize='.01', minQty='.01', minNotional='1', tickSize='.01') for s in symbols}
    def run(account):
        count = 2 + account % 4
        weights = rank.le(count).astype(float) * (.8/count)
        weights = weights.iloc[::(1 + account % 5)]
        return replay(bars, weights, {}, rules, dates[0], dates[-1],
            capital=10000*(1+account*.1), allow_short=True, output_level=level)
    return [str(i) for i in range(accounts)], run


def history_runs(market, package, level):
    from factorlab.research.external_validation.replay import FactorLabIndependentBacktester, build_signal_provider
    def run(version):
        provider = build_signal_provider(version, market, package_dir=package)
        return FactorLabIndependentBacktester().run(provider, market, window_name='twenty',
            start='2006-11-20', end='2026-11-20', output_level=level)
    return ['v69', 'v179', 'v182'], run


def financial(result):
    if isinstance(result, dict):
        return {key: result[key] for key in ('terminal', 'metrics', 'attribution', 'residuals',
            'symbol_fees', 'capacity_usdt', 'max_participation', 'summary')}
    return dict(sp500=result.sp500_metrics, qqq=result.qqq_metrics,
        attribution=result.attribution.to_dict(), audit=result.accounting_audit, summary=result.summary,
        identity={key: getattr(result, key) for key in ('version', 'window', 'case', 'signal_source', 'execution_engine', 'open_price_mode')})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--workload', choices=('account', 'history'), required=True)
    parser.add_argument('--level', choices=('summary', 'standard', 'full'), required=True)
    parser.add_argument('--accounts', type=int, default=12)
    parser.add_argument('--allocations', action='store_true')
    parser.add_argument('--compare', type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    process = psutil.Process()
    task_start = perf_counter()
    window = WindowSpec(name='twenty', start='2006-11-20', end='2026-11-20',
        market_subdir='fixtures/history', benchmark_file='fixtures/history/long_benchmark.parquet',
        window_role='long_overlap', default_omit_sndk=False)
    market = load_market_panel(args.data, window)
    if args.workload == 'account':
        names, run = account_runs(market, args.accounts, args.level)
    else:
        names, run = history_runs(market, args.data, args.level)
    preparation = perf_counter() - task_start
    if args.allocations:
        tracemalloc.start()
    io_before = process.io_counters()
    cpu_start = process_time()
    computation = serialization = 0.
    summaries = {}
    allocated_blocks = []
    peak_traced = 0
    max_private = process.memory_info().private
    psutil.cpu_percent()
    for i, name in enumerate(names):
        started = perf_counter()
        result = run(i if args.workload == 'account' else name)
        computation += perf_counter()-started
        summaries[name] = financial(result)
        memory = process.memory_info()
        max_private = max(max_private, memory.private)
        if args.allocations:
            snapshot = tracemalloc.take_snapshot()
            allocated_blocks.append(sum(stat.count for stat in snapshot.statistics('filename')))
            peak_traced = max(peak_traced, tracemalloc.get_traced_memory()[1])
            del snapshot
        started = perf_counter()
        with (args.output/(name+'.pickle')).open('wb') as stream:
            pickle.dump(result, stream, protocol=5)
        serialization += perf_counter()-started
        del result
    cpu_seconds = process_time()-cpu_start
    if args.allocations:
        tracemalloc.stop()
    financial_file = args.output/'financial.json'
    financial_file.write_text(json.dumps(summaries, default=serializable, indent=2, sort_keys=True), encoding='utf-8')
    task_seconds = perf_counter()-task_start
    io_after = process.io_counters()
    exact = None
    if args.compare:
        expected = json.loads((args.compare/'financial.json').read_text(encoding='utf-8'))
        actual = json.loads(financial_file.read_text(encoding='utf-8'))
        exact = actual == expected
        if not exact:
            from benchmark_p12_03 import assert_equal
            assert_equal(actual, expected)
    memory = process.memory_info()
    report = dict(workload=args.workload, output_level=args.level, accounts=len(names),
        input=str(args.data.resolve()), input_kind='real_historical_equities' if args.workload == 'history' else 'historical_equities_engineering_accounts',
        commit=subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip(),
        python=sys.version, platform=platform.platform(), numpy=np.__version__, pandas=pd.__version__,
        preparation_seconds=preparation, computation_seconds=computation,
        serialization_seconds=serialization, task_seconds=task_seconds, cpu_seconds=cpu_seconds,
        peak_private_bytes=memory.peak_pagefile, max_observed_private_bytes=max_private,
        peak_working_set_bytes=memory.peak_wset,
        written_bytes=io_after.write_bytes-io_before.write_bytes,
        result_bytes=sum(p.stat().st_size for p in args.output.glob('*.pickle')),
        financial_report_bytes=financial_file.stat().st_size,
        allocations_instrumented=args.allocations, live_traced_blocks=allocated_blocks,
        peak_traced_bytes=peak_traced, financial_exact=exact,
        host_cpu_percent=psutil.cpu_percent(), numerical_threads=1)
    (args.output/'measurements.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report), flush=True)


if __name__ == '__main__':
    main()
