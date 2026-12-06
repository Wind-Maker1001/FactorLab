"""Single preregistered no-transfer control on the disclosed sleeve returns."""
import argparse
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / 'src'))
from factorlab.research.monte_carlo import _loss_tail


def main():
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument('--study-root', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    study = json.loads((args.study_root / 'study.json').read_text())
    cohort = json.loads((args.study_root / 'cohort.json').read_text())
    dates = pd.to_datetime([r['at'] for r in study['methods']['equal']['daily']], utc=True)
    paths = [Path(cohort['source_package']) / f for f in cohort['source_files']]
    frames = [pd.read_parquet(p) for p in paths]
    if not frames[0].index.equals(frames[1].index):
        raise ValueError('source calendars differ')
    series = []
    for frame in frames:
        values = frame.net_daily.copy()
        values.index = pd.to_datetime(values.index, utc=True).normalize()
        series.append(values.loc[dates].to_numpy())
    returns = np.column_stack(series)
    if not np.isfinite(returns).all():
        raise ValueError('non-finite sleeve returns')
    post_cost_nav = 10000 / (1 + .0005 * .95)
    capital = np.full(2, .475 * post_cost_nav)
    cash = .05 * post_cost_nav
    prior_nav = 10000.
    daily = []
    for date, values in zip(dates, returns):
        capital *= 1 + values
        nav = float(cash + capital.sum())
        daily.append({'at': date.isoformat(), 'net_return': nav / prior_nav - 1, 'nav': nav})
        prior_nav = nav
    vector = np.array([row['net_return'] for row in daily])
    output = {
        'status': 'COMPLETED', 'evidence_class': 'HISTORICAL_EXPLORATION',
        'qualification': cohort['strict_pit_qualification'],
        'source_files': [str(p) for p in paths],
        'protocol': 'fixed-capital-protocol.json', 'observations': len(daily),
        'entry_cost_usd': 10000 - post_cost_nav,
        'subsequent_transfer_cost_usd': 0,
        'terminal_nav': prior_nav,
        'cumulative_net_return': prior_nav / 10000 - 1,
        'annualized_volatility': float(vector.std(ddof=1) * np.sqrt(252)),
        'daily_cvar95': float(_loss_tail(-vector, .95)[1]),
        'terminal_sleeve_weights': (capital / prior_nav).tolist(),
        'terminal_cash_weight': cash / prior_nav,
        'daily': daily,
        'new_significance_tests': 0,
    }
    args.output.write_text(json.dumps(output, indent=2, allow_nan=False) + '\n')
    print(json.dumps({k: v for k, v in output.items() if k != 'daily'}, indent=2))


if __name__ == '__main__':
    main()
