"""Summarize descriptive validation-selected mechanism tracks and paired combinations."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'src'))
import numpy as np
import pandas as pd
from factorlab.metrics.robustness import RobustnessOptions, holm_adjust, mean_uncertainty


def run(args):
    records = json.loads((args.results/'paths.json').read_text())
    contract = json.loads(args.config.read_text())['contract']
    tracks, measurements, cache = {}, [], {}
    for row in records:
        root = Path(row['path'])
        if row['path'] not in cache:
            daily = pd.read_csv(root/'daily.csv', index_col=0, parse_dates=True)['return']
            fills = pd.read_csv(root/'fills.csv')
            snapshots = pd.read_parquet(root/'snapshots.parquet')
            opened = snapshots.loc[snapshots.phase.eq('open')]
            exposure = opened[['long_notional', 'short_notional', 'net_notional']].div(opened.equity, axis=0)
            summary = json.loads((root/'summary.json').read_text())
            cache[row['path']] = (daily, dict(**summary,
                mean_long=float(exposure.long_notional.mean()),
                mean_short=float(exposure.short_notional.mean()),
                mean_absolute_net=float(exposure.net_notional.abs().mean()),
                max_absolute_net=float(exposure.net_notional.abs().max()),
                executed_turnover_initial_capital=float((fills.quantity*fills.price).sum()/
                    contract['portfolio']['initial_capital_usdt']),
                slippage_usdt=float(fills.slippage_usdt.sum())))
        daily, measurement = cache[row['path']]
        measurements.append(dict(fold=row['fold'], track=row['track'], case=row['case'], **measurement))
        tracks.setdefault((row['track'], row['case']), []).append(daily)
    expected = []
    for path in sorted(args.results.glob('fold-*/diagnostic-validation-lock.json')):
        window = json.loads(path.read_text())['fold']['test']
        start, end = map(pd.Timestamp, window)
        expected.extend(pd.date_range(start, end-pd.Timedelta(days=1), freq='D')+pd.Timedelta(hours=23))
    expected = pd.DatetimeIndex(expected).sort_values()
    assembled = {}
    for key, parts in tracks.items():
        values = pd.concat(parts).sort_index()
        if not values.index.is_unique:
            raise ValueError(f'overlapping diagnostic dates: {key}')
        if not values.index.isin(expected).all():
            raise ValueError(f'diagnostic dates outside locked tests: {key}')
        assembled[key] = values.reindex(expected)
    tracks = assembled
    args.output.mkdir(parents=True, exist_ok=False)
    pd.DataFrame(measurements).to_csv(args.output/'fold-exposure-and-turnover.csv', index=False)
    summaries = []
    for (track, case), returns in tracks.items():
        if not returns.index.is_unique:
            raise ValueError(f'overlapping diagnostic dates: {track} {case}')
        complete = returns.notna().all()
        curve = np.r_[1., (1+returns).cumprod().to_numpy()]
        summaries.append(dict(track=track, case=case, days=len(returns),
            valid_days=int(returns.notna().sum()),
            compounded_return=float(curve[-1]-1) if complete else None,
            max_drawdown=float((1-curve/np.maximum.accumulate(curve)).max()) if complete else None))
        returns.to_csv(args.output/(track+'-'+case+'-returns.csv'))
    comparisons = []
    for case in sorted({case for _, case in tracks}):
        single = tracks[('best-single', case)]
        for (name, matching_case), returns in tracks.items():
            if matching_case != case or name == 'best-single':
                continue
            if not returns.index.equals(single.index):
                raise ValueError('diagnostic paired dates differ')
            spread = returns-single
            calendar = pd.date_range(spread.index.min(), spread.index.max(), freq='D')
            evidence = mean_uncertainty(spread.reindex(calendar).to_numpy(),
                signal_dates=len(spread), options=RobustnessOptions(holding_days=7, **contract['inference']),
                identity=f'p11-05/descriptive/{name}/{case}/best-single')
            comparisons.append(dict(track=name, case=case, **evidence))
    paired = pd.DataFrame(comparisons)
    paired['holm_p_value'] = holm_adjust(paired.hac_p_value, family_size=len(paired))
    paired.to_csv(args.output/'paired-vs-single.csv', index=False)
    (args.output/'tracks.json').write_text(json.dumps(dict(tracks=summaries,
        selection='VALIDATION_ONLY_WITHIN_FROZEN_REGISTRY',
        inference='DESCRIPTIVE_ADDITIONAL_TRACKS_NOT_PREREGISTERED_PROMOTION_CANDIDATES'), indent=2))
    print(json.dumps(dict(tracks=len(summaries), comparisons=len(paired),
        combination_base=next(r for r in summaries if r['track']=='best-combination' and r['case']=='base'),
        single_base=next(r for r in summaries if r['track']=='best-single' and r['case']=='base'))), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('results', 'config', 'output'):
        parser.add_argument('--'+name, type=Path, required=True)
    run(parser.parse_args())
