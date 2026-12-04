"""Measure complete Paper/Grid accounts without changing execution economics."""
from __future__ import annotations

import argparse
import cProfile
import json
from pathlib import Path
import psutil
from time import perf_counter, process_time

import numpy as np
import pandas as pd

from factorlab.research.cross_sectional_data import ResearchPanel
from factorlab.research.regime_replay import RegimeReplay


def synthetic_account(hours):
    index = pd.date_range('2026-01-01', periods=192 + hours, freq='h', tz='UTC')
    prices = np.r_[100 + np.arange(192) * .02,
                   np.resize([103.82, 98., 94., 98., 104., 109., 104., 98.], hours)]
    bars = pd.DataFrame(dict(open=prices, high=prices+1, low=prices-1,
                             close=prices, volume=1000.), index=index)
    funding = pd.DataFrame(dict(timestamp=index[::8], rate=.0001, mark=prices[::8]))
    metadata = {'BTCUSDT': {'contract': {'filters': [
        dict(filterType='LOT_SIZE', stepSize='0.01', minQty='0.01'),
        dict(filterType='PRICE_FILTER', tickSize='0.01'),
        dict(filterType='MIN_NOTIONAL', notional='1')]}}}
    panel = ResearchPanel({'BTCUSDT': bars}, {'BTCUSDT': funding}, metadata, [])
    spec = dict(symbols=['BTCUSDT'], grid_symbol='BTCUSDT',
        signal_candidates=['dual_ma_24_168', 'time_momentum_24_168'],
        folds=[dict(train=[index[0], index[191]], test=[index[192], index[-1]])],
        execution=dict(capital=1000., fee_rate=.001, slippage_bps=2.,
                       participation=.001, rebalance_hours=1),
        grid=dict(order_capital_fraction=.1, inventory_capital_fraction=.8,
                  half_width=.2, levels=8, max_turnover=1000., max_drawdown=.9,
                  breakout='pause'))
    engine = RegimeReplay(panel, spec)
    schedule = pd.DataFrame(dict(candidate=1., risk=1.), index=engine.close.index)
    schedule.loc[index[192 + hours//2]:, 'risk'] = .5
    return engine, schedule, index[192], index[-1] + pd.Timedelta(hours=1)


def measured_account(task):
    engine, schedule, start, end = task
    wall, cpu = perf_counter(), process_time()
    account = engine.run('grid', schedule, start, end)
    process = psutil.Process()
    times = process.cpu_times()
    return account, dict(pid=process.pid, wall_seconds=perf_counter()-wall,
        cpu_seconds=process_time()-cpu, process_cpu_seconds=times.user + times.system,
        memory=process.memory_info()._asdict())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--hours', type=int, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--profile', action='store_true')
    parser.add_argument('--legacy-history', action='store_true')
    parser.add_argument('--audit', action='store_true')
    parser.add_argument('--data', type=Path)
    parser.add_argument('--schedule', type=Path)
    parser.add_argument('--start', default='2024-03-01T00:00:00Z')
    parser.add_argument('--entry-factor', type=float, default=1.)
    parser.add_argument('--participation', type=float)
    parser.add_argument('--accounts', type=int, default=1)
    parser.add_argument('--workers', type=int, choices=(1, 2), default=1)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    if args.data:
        from factorlab.research.cross_sectional_data import load_public_panel
        spec = json.loads(Path('configs/research/p19_06_regime_optimization.json').read_text())
        panel = load_public_panel(args.data, spec['data_version'], symbols=spec['symbols'])
        engine = RegimeReplay(panel, spec)
        if args.schedule:
            schedule = pd.read_csv(args.schedule, index_col=0, parse_dates=True)
            schedule.index = pd.to_datetime(schedule.index, utc=True)
        else:
            schedule = pd.DataFrame(dict(candidate=args.entry_factor, risk=1.), index=engine.close.index)
        start = pd.Timestamp(args.start)
        end = start + pd.Timedelta(hours=args.hours)
    else:
        engine, schedule, start, end = synthetic_account(args.hours)
    if args.participation is not None:
        engine.spec['execution']['participation'] = args.participation
    engine.research_event_journal = not args.legacy_history
    engine.output_level = 'audit' if args.audit else 'summary'
    profiler = cProfile.Profile() if args.profile else None
    wall, cpu = perf_counter(), process_time()
    if profiler:
        profiler.enable()
    tasks = [(engine, schedule, start, end)] * args.accounts
    if args.workers == 1:
        results = list(map(measured_account, tasks))
    else:
        from concurrent.futures import ProcessPoolExecutor
        from multiprocessing import get_context
        with ProcessPoolExecutor(max_workers=args.workers, mp_context=get_context('spawn')) as pool:
            results = list(pool.map(measured_account, tasks))
    account = results[0][0]
    if profiler:
        profiler.disable()
        profiler.dump_stats(str(args.output / 'profile.pstats'))
    measurement = dict(hours=args.hours, wall_seconds=perf_counter()-wall,
                       cpu_seconds=process_time()-cpu,
                       memory=psutil.Process().memory_info()._asdict(), metrics=account.metrics)
    measurement.update(accounts=args.accounts, workers=args.workers,
                       processes=[item for _, item in results])
    worker_peaks, worker_cpu = {}, {}
    for _, measured in results:
        memory = measured['memory']
        peak = memory.get('peak_wset', memory['rss'])
        worker_peaks[measured['pid']] = max(worker_peaks.get(measured['pid'], 0), peak)
        worker_cpu[measured['pid']] = max(worker_cpu.get(measured['pid'], 0),
                                         measured['process_cpu_seconds'])
    parent_memory = measurement['memory']
    measurement['process_tree_cpu_seconds'] = measurement['cpu_seconds'] + (
        sum(worker_cpu.values()) if args.workers > 1 else 0)
    measurement['process_tree_peak_rss_upper_bound'] = (
        parent_memory.get('peak_wset', parent_memory['rss']) + sum(worker_peaks.values())
        if args.workers > 1 else max(worker_peaks.values()))
    for other, _ in results[1:]:
        pd.testing.assert_frame_equal(account.daily, other.daily)
        pd.testing.assert_frame_equal(account.fills, other.fills)
        pd.testing.assert_frame_equal(account.events, other.events)
        assert account.metrics == other.metrics
    account.daily.to_csv(args.output / 'daily.csv')
    account.fills.to_csv(args.output / 'fills.csv', index=False)
    account.events.to_csv(args.output / 'events.csv', index=False)
    if account.audit is not None:
        from factorlab.experiments.grid_paper import _write
        account.audit['daily'].to_csv(args.output / 'hourly.csv', index=False)
        account.audit['funding_ledger'].to_csv(args.output / 'funding.csv', index=False)
        from dataclasses import asdict
        _write(args.output / 'account-audit.json', account.audit['result'])
        _write(args.output / 'order-events.json', [asdict(event) for event in account.audit['order_events']])
    (args.output / 'measurement.json').write_text(json.dumps(measurement, indent=2) + '\n')
    print(json.dumps(measurement), flush=True)


if __name__ == '__main__':
    main()
