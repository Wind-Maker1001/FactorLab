"""Descriptive time and asset concentration; no hypothetical asset-removal account replay."""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd


def run(args):
    daily = pd.read_csv(args.attribution/'daily-exposure-returns.csv')
    daily['timestamp'] = pd.to_datetime(daily.timestamp, utc=True)
    assets = pd.read_csv(args.attribution/'asset-attribution.csv')
    rows, concentration = [], []
    for (rank, case), frame in daily.groupby(['rank', 'case']):
        frame = frame.sort_values('timestamp')
        groups = [('fold', frame.groupby('fold')),
                  ('quarter', frame.groupby(frame.timestamp.dt.strftime('%Y-Q') +
                                            frame.timestamp.dt.quarter.astype(str)))]
        for dimension, grouped in groups:
            for name, group in grouped:
                returns = group.return_value
                rows.append(dict(rank=int(rank), case=case, dimension=dimension, period=name,
                    days=len(group), valid_days=int(returns.notna().sum()),
                    compounded_return=float((1+returns).prod()-1) if returns.notna().all() else None,
                    mean_daily_return=float(returns.mean()), mean_net=float(group.net.mean()),
                    mean_gross=float(group.gross.mean())))
        rolling = frame.return_value.rolling(60, min_periods=60).apply(
            lambda values: np.prod(1+values)-1, raw=True).dropna()
        symbol_pnl = assets.loc[assets['rank'].eq(rank)&assets.case.eq(case)].groupby('symbol').net_pnl.sum()
        ordered = symbol_pnl.sort_values()
        concentration.append(dict(rank=int(rank), case=case,
            rolling_60d_windows=len(rolling), rolling_60d_positive_fraction=float(rolling.gt(0).mean()),
            rolling_60d_min=float(rolling.min()), rolling_60d_max=float(rolling.max()),
            total_fold_reset_pnl_usdt=float(symbol_pnl.sum()),
            largest_positive_asset=str(ordered.index[-1]), largest_positive_pnl_usdt=float(ordered.iloc[-1]),
            largest_negative_asset=str(ordered.index[0]), largest_negative_pnl_usdt=float(ordered.iloc[0]),
            positive_assets=int(symbol_pnl.gt(0).sum()), negative_assets=int(symbol_pnl.lt(0).sum()),
            top_three_absolute_pnl_share=float(symbol_pnl.abs().nlargest(3).sum()/symbol_pnl.abs().sum())))
    args.output.mkdir(parents=True, exist_ok=False)
    pd.DataFrame(rows).to_csv(args.output/'time-stability.csv', index=False)
    assets.groupby(['rank', 'case', 'symbol']).net_pnl.sum().to_csv(args.output/'asset-total-pnl.csv')
    (args.output/'concentration.json').write_text(json.dumps(dict(tracks=concentration,
        interpretation='DESCRIPTIVE_REALIZED_CONCENTRATION_NOT_COUNTERFACTUAL_ASSET_REMOVAL',
        rolling_windows='OBSERVED_DISJOINT_TEST_DAYS; OVERLAPPING_WINDOWS_NOT_INDEPENDENT'), indent=2))
    print(json.dumps(dict(tracks=len(concentration), time_groups=len(rows))), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--attribution', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    run(parser.parse_args())
