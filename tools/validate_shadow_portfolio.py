"""Compare archived independent sleeve sequences with archived portfolio decisions."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

# Allow an isolated interpreter to select this checkout without importing inputs.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from factorlab.strategies.risk_budget import BudgetState, combine_targets


SLEEVES = {'trend': '01_sleeve_v11900_trend', 'swing': '02_sleeve_k11709_swing',
           'quiet': '03_sleeve_z7780_quiet', 'mixed': '04_sleeve_d12086_mixed'}
VARIANTS = {'expanded_equal': '05_combined_expanded_equal',
            'expanded_dynamic': '06_combined_expanded_dynamic',
            'native_pools_equal': '07_combined_native_pools_equal',
            'native_pools_dynamic': '08_combined_native_pools_dynamic'}


def compare(root, variant, window, case):
    mode, method = variant.rsplit('_', 1)
    pool = 'expanded_full38' if mode == 'expanded' else 'native_pools'
    portfolio = root / VARIANTS[variant] / 'backtest' / variant / window / case
    allocation = pd.read_parquet(portfolio / 'allocation.parquet')
    expected = pd.read_parquet(portfolio / 'targets.parquet').set_index('date')
    symbols = [c for c in expected.columns if c != 'signal_date']
    returns, targets = {}, {}
    for sleeve, package in SLEEVES.items():
        folder = root / package / 'backtest' / pool / window / case
        returns[sleeve] = pd.read_parquet(folder / 'daily.parquet').net_daily
        targets[sleeve] = pd.read_parquet(folder / 'targets.parquet').set_index('date')[symbols]
    daily = pd.DataFrame(returns)
    targets = {s: frame.reindex(daily.index).ffill().fillna(0.) for s, frame in targets.items()}
    budget = BudgetState(tuple(SLEEVES), method)
    cursor = 0
    errors = dict(budget=0., target=0., diagnostics=0.)
    for row in allocation.itertuples(index=False):
        while cursor < len(daily) and daily.index[cursor] <= row.signal_date:
            budget.append(daily.index[cursor].date().isoformat(), daily.iloc[cursor].to_dict())
            cursor += 1
        weights = budget.update(row.signal_date.date().isoformat())
        result, diagnostic = combine_targets({s: t.loc[row.date].to_dict() for s, t in targets.items()}, weights, symbols)
        errors['budget'] = max(errors['budget'], max(abs(weights[s] - getattr(row, 'budget_' + s)) for s in SLEEVES))
        errors['target'] = max(errors['target'], float(np.max(np.abs(np.array(list(result.values())) - expected.loc[row.date, symbols].to_numpy(dtype=float)))))
        errors['diagnostics'] = max(errors['diagnostics'], max(abs(value - getattr(row, key)) for key, value in diagnostic.items()))
        information = None if pd.isna(row.allocation_information_date) else row.allocation_information_date.date().isoformat()
        if information != budget.information_date:
            raise ValueError(f'allocation information date differs at {row.date}')
    return dict(variant=variant, window=window, case=case, decisions=len(allocation),
                completed_sessions=cursor, max_absolute_error=errors,
                final_budget=asdict(budget))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--delivery-root', type=Path, required=True)
    parser.add_argument('--window', choices=['early', 'development', 'recent'], default='development')
    parser.add_argument('--case', choices=['normal', 'stress'], default='normal')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    results = [compare(args.delivery_root, variant, args.window, args.case) for variant in VARIANTS]
    args.output.write_text(json.dumps(results, indent=2, allow_nan=False), encoding='utf-8')
    print(json.dumps([{k: v for k, v in r.items() if k != 'final_budget'} for r in results], indent=2))
    if any(max(r['max_absolute_error'].values()) > 1e-9 for r in results):
        raise SystemExit('archive parity exceeds 1e-9')


if __name__ == '__main__':
    main()
