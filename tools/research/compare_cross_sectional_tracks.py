"""Paired daily inference for prelocked validation-rank tracks and matched controls."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'src'))
import pandas as pd

from factorlab.metrics.robustness import RobustnessOptions, holm_adjust, mean_uncertainty


def run(args):
    contract = json.loads(args.config.read_text())['contract']
    options = RobustnessOptions(holding_days=7, **contract['inference'])
    controls = {}
    roots = [args.benchmarks, args.bh]
    if args.adverse_benchmarks:
        roots.extend([args.adverse_benchmarks, args.adverse_bh])
    cases = ('base', 'double_cost', 'execution_stress') + (('adverse_funding',) if args.adverse_benchmarks else ())
    family_size = 4*len(cases)*8
    for root in roots:
        for path in sorted(root.glob('fold-*/*/*/daily.csv')):
            name, case = path.parent.parent.name, path.parent.name
            daily = pd.read_csv(path, index_col=0, parse_dates=True)
            controls.setdefault((name, case), []).append(daily['return'])
    controls = {key: pd.concat(parts).sort_index() for key, parts in controls.items()}
    rows = []
    for rank in range(1, 5):
        for case in cases:
            strategy = pd.read_csv(args.tracks/f'rank-{rank}-{case}-returns.csv', index_col=0, parse_dates=True).iloc[:, 0]
            for (name, control_case), control in controls.items():
                if case != control_case:
                    continue
                if not strategy.index.equals(control.index):
                    raise ValueError(f'paired calendar differs: {name} {case}')
                spread = strategy-control
                # Restore calendar gaps between disjoint folds for HAC/MBB.
                calendar = pd.date_range(spread.index.min(), spread.index.max(), freq='D')
                values = spread.reindex(calendar)
                evidence = mean_uncertainty(values.to_numpy(), signal_dates=len(spread),
                    options=options, identity=f'p11-05/rank-{rank}/{case}/{name}')
                rows.append(dict(validation_rank=rank, case=case, benchmark=name, **evidence))
    result = pd.DataFrame(rows)
    result['holm_p_value'] = holm_adjust(result.hac_p_value, family_size=family_size)
    args.output.mkdir(parents=True, exist_ok=False)
    result.to_csv(args.output/'paired-daily-spreads.csv', index=False)
    (args.output/'scope.json').write_text(json.dumps(dict(comparisons=len(result),
        family_size=family_size, outcome_selection=False, inference='PAIRED_HAC_AND_MOVING_BLOCKS',
        adverse_funding_included=bool(args.adverse_benchmarks)), indent=2))
    print(json.dumps(dict(comparisons=len(result),
        significant_positive=int((result['mean'].gt(0)&result.holm_p_value.lt(.05)).sum()))), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('config', 'tracks', 'benchmarks', 'bh', 'output'):
        parser.add_argument('--'+name, type=Path, required=True)
    parser.add_argument('--adverse-benchmarks', type=Path)
    parser.add_argument('--adverse-bh', type=Path)
    args = parser.parse_args()
    if bool(args.adverse_benchmarks) != bool(args.adverse_bh):
        parser.error('both adverse benchmark roots are required together')
    run(args)
