"""Compare the common converter with archived pre-admission combination orders."""
import argparse
import json
from pathlib import Path
import sys

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from factorlab.strategies.signal_orders import target_weights_to_orders


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ledger-root', type=Path, required=True)
    parser.add_argument('--market-root', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    daily = pd.read_parquet(args.ledger_root / 'daily.parquet')
    positions = pd.read_parquet(args.ledger_root / 'positions.parquet')
    targets = pd.read_parquet(args.ledger_root / 'targets.parquet')
    expected = pd.read_parquet(args.ledger_root / 'orders_reconstructed.parquet')
    symbols = list(positions.columns)
    calendar = pd.read_parquet(args.market_root / 'benchmark.parquet').index
    bars = {s: pd.read_parquet(args.market_root / (s + '.parquet')).reindex(calendar) for s in symbols}
    error, count = 0., 0
    for _, row in targets.iterrows():
        day, signal = row['date'], row['signal_date']
        prior = daily.index[daily.index < day]
        held = positions.loc[prior[-1]].to_dict() if len(prior) else dict.fromkeys(symbols, 0.)
        nav = daily.at[prior[-1], 'nav'] if len(prior) else 300000.
        orders = target_weights_to_orders(
            target_weights={s: row[s] for s in symbols}, symbols=symbols,
            close={s: b.at[signal, 'close'] for s, b in bars.items()},
            volume={s: b.at[signal, 'volume'] for s, b in bars.items()}, quantities=held,
            nav=nav, factory_version=208)
        original = expected.loc[expected.execution_date == day].sort_values('order_sequence')
        if len(original) != len(orders):
            raise ValueError(f'order count differs on {day}')
        for actual, archived in zip(orders, original.itertuples()):
            if actual['ticker'] != archived.ticker or actual['direction'] != archived.side:
                raise ValueError(f'order identity/sequence differs on {day}')
            error = max(error, abs(actual['amount'] - archived.quantity))
            count += 1
    report = dict(decisions=len(targets), orders=count, max_absolute_quantity_error=error,
                  sizing='previous-close NAV and holdings, factory208 band and prior-volume cap')
    args.output.write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report, indent=2))
    if error > 1e-8:
        raise SystemExit('reconstructed order quantity differs')


if __name__ == '__main__':
    main()
