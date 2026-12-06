"""Capital sensitivity through the existing constrained Funding Carry replay."""
import argparse
from copy import deepcopy
from decimal import Decimal as D
import json
from pathlib import Path
from types import SimpleNamespace
import time

import numpy as np
import pandas as pd

from factorlab.research.cross_sectional_parallel import _load_inputs
from factorlab.research.cross_sectional_economics import replay_window
from factorlab.research.execution_tca.capacity import ImpactModel, fixed_fill_impact
from factorlab.research.execution_tca.report import dumps


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--registered-replay', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--capitals', nargs='+', type=float, default=[10000, 100000, 1000000])
    parser.add_argument('--coefficients', nargs='+', type=str, default=['0', '0.5', '1'])
    args = parser.parse_args()
    if any(not np.isfinite(c) or c <= 0 for c in args.capitals):
        parser.error('finite positive capital required')
    args.output.mkdir(parents=True, exist_ok=False)
    bars, funding, rules, definition = _load_inputs(args.registered_replay / 'replay-inputs')
    spec = definition['replays'][0]
    target_root = args.registered_replay / 'target-inputs'
    target_index = pd.to_datetime(np.load(target_root / 'index.npy', mmap_mode='r'), utc=True)
    targets = pd.DataFrame(np.load(target_root / (spec['target_key'] + '.npy'), mmap_mode='r'),
                           index=target_index, columns=list(bars), copy=False)
    liquidity = {}
    for symbol, frame in bars.items():
        if not (frame.index.to_series().diff().dropna() == pd.Timedelta(hours=1)).all():
            raise ValueError('this experiment requires hourly input bars')
        returns = np.log(frame.close).diff()
        liquidity[symbol] = pd.DataFrame(dict(
            sigma=returns.rolling(168, min_periods=24).std().shift(1),
            volume=frame.volume.rolling(168, min_periods=24).mean().shift(1)))
    with (args.output / 'capacity.jsonl').open('w', encoding='utf-8') as stream:
        for capital in args.capitals:
            started = time.perf_counter()
            changed = deepcopy(definition)
            wallet = changed['contract']['portfolio']
            fraction = wallet['spot_initial_capital_usdt'] / wallet['initial_capital_usdt']
            wallet['initial_capital_usdt'] = capital
            wallet['spot_initial_capital_usdt'] = capital * fraction
            native = replay_window(bars, funding, rules, targets, spec['window'], changed, spec['case'], output_level='full')
            fills = native['fills'].copy().rename(columns={'slippage_usdt': 'slippage_cost'})
            fills['notional'] = fills.quantity.abs() * fills.price
            summary = native['summary']
            attempts = summary['trades'] + summary['rejected_orders']
            result = SimpleNamespace(fills=fills, daily=native['daily'], initial_capital=capital,
                                     diagnostics=dict(fill_rate=summary['trades'] / attempts if attempts else None))
            # Aggregate bucket demand before the nonlinear impact model so fill
            # splitting cannot make the modeled participation artificially small.
            bucket_quantity = fills.groupby(['symbol', 'timestamp']).quantity.sum()

            def historical_liquidity(fill):
                frame = liquidity[fill.symbol]
                at = pd.Timestamp(fill.timestamp)
                position = frame.index.searchsorted(at, side='right') - 1
                if position < 0:
                    raise ValueError('no pre-existing liquidity estimate')
                row = frame.iloc[position]
                if not np.isfinite(row.sigma) or not np.isfinite(row.volume):
                    raise ValueError('insufficient pre-fill liquidity history')
                return D(str(bucket_quantity.loc[(fill.symbol, fill.timestamp)])), D(str(row.volume)), D(str(row.sigma))

            for coefficient in args.coefficients:
                model = ImpactModel(D(coefficient), '1 hour; lagged 168 hourly bars, min 24', 'base_units',
                                    'SCENARIO_ASSUMPTION', 'declared sensitivity grid, not calibrated')
                row = fixed_fill_impact(result, model, historical_liquidity)
                shortfalls = row['unsubmitted_target_shortfall_by_instrument']
                for event in native['audit']:
                    if isinstance(event, dict) and 'unfilled' in event:
                        symbol = event['symbol']
                        shortfalls[symbol] = shortfalls.get(symbol, D(0)) + D(str(event['unfilled']))
                row.update(shortfall_coverage='filled attempts plus audited wholly rejected requests',
                           replay_rejected_attempts=summary['rejected_orders'], replay_trades=summary['trades'],
                           baseline_funding=summary['funding'], replay_max_gross=summary['max_gross'],
                           maximum_daily_gross_to_nav=float(native['daily']['gross'].max()),
                           replay_demand_participation=native['max_participation'],
                           replay_capacity_usdt=native['capacity_usdt'],
                           replay_seconds=time.perf_counter() - started,
                           strategy_estimand='frozen target schedule, capital replayed; impact fixed-fill cash overlay')
                stream.write(dumps(row) + '\n')
                stream.flush()
                print(dumps(row), flush=True)


if __name__ == '__main__':
    main()
