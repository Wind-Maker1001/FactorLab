"""Validate incremental accounting with archived fills and frozen market marks."""
import argparse
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from factorlab.trading.shadow_account import ShadowAccount, ShadowPolicy


PACKAGES = ['01_sleeve_v11900_trend', '02_sleeve_k11709_swing',
            '03_sleeve_z7780_quiet', '04_sleeve_d12086_mixed']


def compare(folder, market, count):
    daily = pd.read_parquet(folder / 'daily.parquet').iloc[:count]
    positions = pd.read_parquet(folder / 'positions.parquet').loc[daily.index]
    fills = pd.read_parquet(folder / 'fills.parquet')
    symbols = tuple(positions.columns)
    calendar = pd.read_parquet(market / 'benchmark.parquet').index
    bars = {s: pd.read_parquet(market / (s + '.parquet')).reindex(calendar) for s in symbols}
    book = ShadowAccount(symbols)
    errors = dict(nav=0., cash=0., net_daily=0., financing=0., borrow=0., positions=0.)
    for day, row in daily.iterrows():
        ordered = [(f.ticker, f.qty) for f in fills.loc[fills.date == day].itertuples()]
        previous = {s: b.loc[b.index < day, 'close'].iloc[-1] for s, b in bars.items()}
        opening = {s: b.at[day, 'open'] for s, b in bars.items()}
        close = {s: b.at[day, 'close'] for s, b in bars.items()}
        actual = book.session(day.date().isoformat(), previous, opening, close, ordered, ShadowPolicy())
        for field in errors:
            if field == 'positions':
                error = max(abs(book.quantities[s] - positions.at[day, s]) for s in symbols)
            else:
                error = abs(actual[field] - row[field])
            errors[field] = max(errors[field], float(error))
        if bool(actual['margin_call']) != bool(row.margin_call):
            raise ValueError(f'margin state differs on {day}')
    return dict(account=str(folder), sessions=len(daily),
                input='archived executed fills; validates accounting, not target sizing or opening admission',
                max_absolute_error=errors)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--delivery-root', type=Path, required=True)
    parser.add_argument('--market-root', type=Path, required=True)
    parser.add_argument('--sessions', type=int, default=130)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    results = [compare(args.delivery_root / package / 'backtest' / pool / 'development/normal',
                       args.market_root, args.sessions)
               for pool in ('expanded_full38', 'native_pools') for package in PACKAGES]
    args.output.write_text(json.dumps(results, indent=2, allow_nan=False), encoding='utf-8')
    print(json.dumps(results, indent=2))
    if any(max(r['max_absolute_error'].values()) > 1e-6 for r in results):
        raise SystemExit('account parity exceeds 1e-6')


if __name__ == '__main__':
    main()
