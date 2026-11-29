"""Summarize prelocked validation-rank tracks without retrospective winner selection."""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd


def run(args):
    args.output.mkdir(parents=True, exist_ok=False)
    rows, tracks = [], {}
    for path in sorted(args.results.glob('fold-*/economic-validation-lock.json')):
        lock = json.loads(path.read_text(encoding='utf-8'))
        for rank, selected in enumerate(lock['selected'], 1):
            cases = ('base', 'double_cost', 'execution_stress') + (('adverse_funding',) if args.adverse_results else ())
            for case in cases:
                fold_root = args.adverse_results/path.parent.name if case == 'adverse_funding' else path.parent
                root = fold_root/selected['id']/case
                daily = pd.read_csv(root/'daily.csv', index_col=0, parse_dates=True)
                summary = json.loads((root/'summary.json').read_text())
                rows.append(dict(fold=path.parent.name, validation_rank=rank, case=case,
                                 candidate=selected['id'], **summary))
                tracks.setdefault((rank, case), []).append(daily['return'])
    pd.DataFrame(rows).to_csv(args.output/'fold-results.csv', index=False)
    aggregates = []
    for (rank, case), pieces in tracks.items():
        returns = pd.concat(pieces).sort_index()
        if not returns.index.is_unique:
            raise ValueError('test dates overlap')
        values = np.r_[1., (1+returns).cumprod().to_numpy()]
        complete = returns.notna().all()
        aggregate = dict(validation_rank=rank, case=case, days=len(returns),
            valid_days=int(returns.notna().sum()), all_investable=bool(complete),
            compounded_return=float(values[-1]-1) if complete else None,
            max_drawdown=float((1-values/np.maximum.accumulate(values)).max()) if complete else None,
            annual_arithmetic_mean=float(returns.mean()*365),
            annual_volatility=float(returns.std(ddof=1)*np.sqrt(365)))
        aggregates.append(aggregate)
        returns.to_csv(args.output/f'rank-{rank}-{case}-returns.csv')
    (args.output/'rank-tracks.json').write_text(json.dumps(aggregates, indent=2, allow_nan=False))
    print(json.dumps(aggregates, allow_nan=False), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--results', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--adverse-results', type=Path)
    run(parser.parse_args())
