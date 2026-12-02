"""Advance true private SleeveSignal calculations through short continuous segments."""
import argparse
import json
import os
from pathlib import Path
import sys
import time

for name in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[name] = '1'

import numpy as np
import pandas as pd
import psutil

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from factorlab.strategies.portfolio_configuration import portfolio_configurations
from factorlab.strategies.portfolio_signal_runtime import PortfolioSignalStrategy


SLEEVES = {'trend': 'v11900', 'swing': 'k11709', 'quiet': 'z7780', 'mixed': 'd12086'}
PACKAGES = {'trend': '01_sleeve_v11900_trend', 'swing': '02_sleeve_k11709_swing',
            'quiet': '03_sleeve_z7780_quiet', 'mixed': '04_sleeve_d12086_mixed'}
COMBINED = {'expanded_equal': '05_combined_expanded_equal', 'expanded_dynamic': '06_combined_expanded_dynamic',
            'native_pools_equal': '07_combined_native_pools_equal', 'native_pools_dynamic': '08_combined_native_pools_dynamic'}


def run(args):
    if args.checkpoint_directory:
        args.checkpoint_directory.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(args.signal_source.resolve()))
    from signal_entry import SleeveSignal
    from sector_iterations.common import TICKERS, TRADABLE_TICKERS

    bars = {s: pd.read_parquet(args.market_root / (s + '.parquet')) for s in TICKERS}
    benchmark = pd.read_parquet(args.market_root / 'benchmark.parquet').close
    panels = {k: pd.DataFrame({s: b[k] for s, b in bars.items()}, index=benchmark.index) for k in ('close', 'volume', 'open')}
    dates = benchmark.loc['2019-01-02':].index[:args.sessions]
    sleeves = {s: dict(version=v, signal_parameters={'case': 'normal'}, order_conversion={'factory_version': 208})
               for s, v in SLEEVES.items()}
    variants = portfolio_configurations(sleeves=sleeves, symbols=TRADABLE_TICKERS)
    process = psutil.Process()
    reports = []
    for variant, composition in variants.items():
        mode = 'expanded_full38' if variant.startswith('expanded') else 'native_pools'
        expected_targets, expected_daily = {}, {}
        for sleeve, package in PACKAGES.items():
            folder = args.delivery_root / package / 'backtest' / mode / 'development/normal'
            expected_targets[sleeve] = pd.read_parquet(folder / 'targets.parquet').set_index('date')
            expected_daily[sleeve] = pd.read_parquet(folder / 'daily.parquet')
        folder = args.delivery_root / COMBINED[variant] / 'backtest' / variant / 'development/normal'
        expected_combo = pd.read_parquet(folder / 'targets.parquet').set_index('date')
        expected_allocation = pd.read_parquet(folder / 'allocation.parquet').set_index('date')
        configuration = dict(input_columns=TICKERS, trade_symbols=TRADABLE_TICKERS,
                             symbol_mapping=dict(zip(TICKERS, TICKERS)), portfolio=composition,
                             order_conversion={'factory_version': 208})
        runtime = PortfolioSignalStrategy('offline', 300000, configuration, 'signal_entry', 'SleeveSignal')
        runtime._signal = lambda: SleeveSignal
        state = dict(peak=300000., margin_call=False)
        errors = dict(shadow_target=0., shadow_nav=0., shadow_returns=0., portfolio_target=0., budget=0.)
        maximum_rss = process.memory_info().rss
        largest_checkpoint = 0
        started, cpu = time.perf_counter(), time.process_time()
        decisions = 0
        for position, day in enumerate(dates):
            t = benchmark.index[benchmark.index < day][-1]
            history = benchmark.loc[:t].index
            if args.history_limit:
                history = history[-args.history_limit:]
            result = runtime.calculate_signal(panels['close'].loc[history], panels['volume'].loc[history],
                panels['open'].loc[history], benchmark.loc[history], dict.fromkeys(TRADABLE_TICKERS, 0.),
                300000., state, t, day)
            state = result['state']
            children = state['portfolio']['sleeves']
            for sleeve, child in children.items():
                if day in expected_targets[sleeve].index:
                    expected = expected_targets[sleeve].loc[day, TRADABLE_TICKERS].to_numpy(dtype=float)
                    actual = np.array([child['target'].get(s, 0.) for s in TRADABLE_TICKERS])
                    errors['shadow_target'] = max(errors['shadow_target'], float(np.max(np.abs(expected - actual))))
                if position:
                    errors['shadow_nav'] = max(errors['shadow_nav'], abs(child['account']['nav'] - expected_daily[sleeve].at[t, 'nav']))
            for audit in result['market_state']['shadow_sessions']:
                for sleeve, daily in audit['sleeves'].items():
                    errors['shadow_returns'] = max(errors['shadow_returns'], abs(daily['net_daily'] - expected_daily[sleeve].at[pd.Timestamp(audit['date']), 'net_daily']))
            if result['target_weights'] is not None:
                decisions += 1
                expected = expected_combo.loc[day, TRADABLE_TICKERS].to_numpy(dtype=float)
                actual = np.array([result['target_weights'][s] for s in TRADABLE_TICKERS])
                errors['portfolio_target'] = max(errors['portfolio_target'], float(np.max(np.abs(expected - actual))))
                for sleeve, weight in zip(SLEEVES, state['portfolio']['budget']['weights']):
                    errors['budget'] = max(errors['budget'], abs(weight - expected_allocation.at[day, 'budget_' + sleeve]))
            # A fresh JSON checkpoint is the only state carried across each invocation.
            encoded = json.dumps(state, allow_nan=False)
            state = json.loads(encoded)
            if args.checkpoint_directory and (position == 0 or position >= 62):
                (args.checkpoint_directory / (variant + '-' + day.date().isoformat() + '.json')).write_text(
                    encoded, encoding='utf-8')
            largest_checkpoint = max(largest_checkpoint, len(encoded.encode()))
            maximum_rss = max(maximum_rss, process.memory_info().rss)
        reports.append(dict(variant=variant, sessions=len(dates), decisions=decisions,
                            max_absolute_error=errors, wall_seconds=time.perf_counter() - started,
                            cpu_seconds=time.process_time() - cpu, sampled_peak_rss_bytes=maximum_rss,
                            checkpoint_max_bytes=largest_checkpoint, history_sessions=len(state['portfolio']['budget']['history']),
                            lookback=(args.history_limit or 'all available frozen warmup'),
                            archive_inputs=False))
        args.output.write_text(json.dumps(reports, indent=2), encoding='utf-8')
        print(json.dumps(reports[-1]), flush=True)
    if any(r['max_absolute_error']['shadow_nav'] > 1e-5 or
           max(v for k, v in r['max_absolute_error'].items() if k != 'shadow_nav') > 1e-9 for r in reports):
        raise SystemExit('continuous parity exceeds tolerance')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--signal-source', type=Path, required=True)
    parser.add_argument('--market-root', type=Path, required=True)
    parser.add_argument('--delivery-root', type=Path, required=True)
    parser.add_argument('--sessions', type=int, default=130)
    parser.add_argument('--history-limit', type=int, default=0)
    parser.add_argument('--checkpoint-directory', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    run(parser.parse_args())
