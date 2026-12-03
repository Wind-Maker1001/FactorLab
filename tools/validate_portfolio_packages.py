"""Exercise installed portfolio releases through the ordinary isolated V2 loader."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sys
import time

for name in ('OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'OMP_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[name] = '1'

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from factorlab.strategies.loader import LoadedStrategy
from factorlab.strategies.package import install_package
from factorlab.trading.storage import decode, dumps


def instant(day, hour=16, minute=0):
    return pd.Timestamp(day).tz_localize('America/New_York').replace(hour=hour, minute=minute).tz_convert('UTC').to_pydatetime()


def event_for(recipe, execution, market, benchmark):
    cfg = recipe['configuration']
    cutoff = benchmark.index[benchmark.index < execution][-1]
    dates = benchmark.loc[:cutoff].tail(cfg['history_limit']).index
    symbols, references = {}, {}
    for symbol in cfg['input_columns']:
        bars = pd.read_parquet(market / (symbol + '.parquet')).reindex(dates)
        def scalar(value):
            return None if pd.isna(value) else float(value)
        rows = [dict(observed_at=instant(day), effective_at=instant(day), source='FROZEN_DELIVERY',
                     payload=dict(session=day.date().isoformat(), adjusted_close=scalar(row.close),
                                  adjusted_volume=scalar(row.volume), adjusted_open=scalar(row.open),
                                  price_basis='yahoo_ratio', interval_seconds=86400)) for day, row in bars.iterrows()]
        envelope = dict(history={'closed_bar': rows}, observations={'closed_bar': rows[-1]}, watermark=str(cutoff))
        (symbols if symbol in cfg['trade_symbols'] else references)[symbol] = envelope
    return dict(protocol='FACTORLAB_DECISION_V2', event_id=execution.date().isoformat(), data_type='closed_bar',
                event_time=instant(execution, 9, 30),
                binding=dict(market='ALPACA_US_EQUITY', account_id=recipe['account_id'],
                             instance_id=cfg['strategy_id'], allocation_id=cfg['strategy_id'] + '-usd',
                             strategy_id=cfg['strategy_id']), account={}, symbols=symbols, references=references,
                allocation=dict(cash='300000', positions={}, margin_call=False, nav_adjustment='0'),
                context=dict(execution_session=execution.date().isoformat(), coverage_start=dates[0].date().isoformat(),
                             coverage_end=execution.date().isoformat(),
                             calendar=[dict(date=day.date().isoformat(), open='09:30', close='16:00') for day in [*dates, execution]],
                             factors=dict.fromkeys(cfg['trade_symbols'], '1'),
                             benchmark={cfg['benchmark_series']: dict(series_id=cfg['benchmark_series'], history=[
                                 dict(effective_at=instant(day), observed_at=instant(day),
                                      payload=dict(session=day.date().isoformat(), close=float(benchmark.at[day]))) for day in dates])}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build-plan', type=Path, required=True)
    parser.add_argument('--market-root', type=Path, required=True)
    parser.add_argument('--installed-root', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--budget-import-probe', action='store_true',
                        help='Exercise optimizer imports with explicitly synthetic completed-return history')
    args = parser.parse_args()
    recipes = json.loads(args.build_plan.read_text(encoding='utf-8'))
    benchmark = pd.read_parquet(args.market_root / 'benchmark.parquet').close
    reports = []
    for recipe in recipes:
        if args.budget_import_probe and not recipe['configuration']['version'].endswith('_dynamic'):
            continue
        installed, manifest = install_package(recipe['destination'], args.installed_root)
        state = {}
        started = time.perf_counter()
        sizes, receipts = [], []
        for day in pd.to_datetime(['2019-01-02', '2019-01-03', '2019-01-04']):
            incoming = event_for(recipe, day, args.market_root, benchmark)
            # Recreate the loader to demonstrate that only the serialized checkpoint persists.
            with closing(LoadedStrategy.from_strategy_package(installed, trusted=True, timeout=60)) as loaded:
                decision = loaded.decide(incoming, state)
                receipts.append(loaded.last_worker_receipt)
            state = decode(json.loads(dumps(decision.state)))
            sizes.append(len(dumps(incoming).encode()))
        portfolio = state['checkpoint']['portfolio']
        if len(portfolio['budget']['history']) != 2:
            raise ValueError('installed shadow history failed to advance')
        probe = None
        if args.budget_import_probe:
            # This controlled fixture tests isolated optimizer loading, not historical return parity.
            dates = pd.bdate_range(end='2019-01-03', periods=63)
            portfolio['budget']['history'] = [
                dict(date=day.date().isoformat(), returns=[.001 * ((i + j) % 7 - 3) for j in range(4)])
                for i, day in enumerate(dates)]
            portfolio['budget']['month'] = None
            incoming = event_for(recipe, pd.Timestamp('2019-01-07'), args.market_root, benchmark)
            with closing(LoadedStrategy.from_strategy_package(installed, trusted=True, timeout=60)) as loaded:
                decision = loaded.decide(incoming, state)
                receipts.append(loaded.last_worker_receipt)
            advanced = decision.state['checkpoint']['portfolio']['budget']
            if advanced['month'] != '2019-01' or advanced['information_date'] != '2019-01-04':
                raise ValueError('isolated dynamic budget did not consume the completed cutoff')
            probe = dict(history_source='synthetic controlled fixture', completed_observations=len(advanced['history']),
                         information_date=advanced['information_date'], weights=advanced['weights'])
        reports.append(dict(variant=recipe['configuration']['version'], package_id=manifest['package_id'],
                            package_bytes=Path(recipe['destination']).stat().st_size,
                            sessions=3, completed_shadow_sessions=2, checkpoint_bytes=len(dumps(state).encode()),
                            event_max_bytes=max(sizes), wall_seconds=time.perf_counter() - started,
                            isolated_worker_restart_each_session=True, worker_receipts=receipts,
                            optimizer_import_probe=probe))
        args.output.write_text(json.dumps(reports, indent=2), encoding='utf-8')
        print(json.dumps(reports[-1]), flush=True)


if __name__ == '__main__':
    main()
