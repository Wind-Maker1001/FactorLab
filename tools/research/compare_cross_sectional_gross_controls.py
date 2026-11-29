"""Descriptive paired inference for primary-rank target-gross controls."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'src'))
import pandas as pd
from factorlab.metrics.robustness import RobustnessOptions, holm_adjust, mean_uncertainty


def run(args):
    contract = json.loads(args.config.read_text())['contract']
    receipt = json.loads((args.controls/'summary.json').read_text())
    rows = []
    for track in receipt['tracks']:
        name, case = track['scenario'], track['case']
        control = pd.read_csv(args.controls/(name+'-'+case+'-returns.csv'), index_col=0, parse_dates=True).iloc[:, 0]
        strategy = pd.read_csv(args.tracks/('rank-1-'+case+'-returns.csv'), index_col=0, parse_dates=True).iloc[:, 0]
        if not strategy.index.equals(control.index):
            raise ValueError('target-gross paired dates differ')
        spread = strategy-control
        grid = pd.date_range(spread.index.min(), spread.index.max(), freq='D')
        evidence = mean_uncertainty(spread.reindex(grid).to_numpy(), signal_dates=len(spread),
            options=RobustnessOptions(holding_days=7, **contract['inference']),
            identity=f'p11-05/descriptive/target-gross/{name}/{case}')
        rows.append(dict(control=name, case=case, **evidence))
    frame = pd.DataFrame(rows)
    frame['holm_p_value'] = holm_adjust(frame.hac_p_value, family_size=len(frame))
    args.output.mkdir(parents=True, exist_ok=False)
    frame.to_csv(args.output/'paired.csv', index=False)
    paths = receipt.pop('paths')
    receipt.update(audited_paths=len(paths), failed_audits=sum(not p['audit_passed'] for p in paths),
        inference='DESCRIPTIVE_ADDITIONAL_FAMILY_NOT_PROMOTION_SELECTION')
    (args.output/'summary.json').write_text(json.dumps(receipt, indent=2))
    print(json.dumps(dict(comparisons=len(frame), significant_positive=int(
        (frame['mean'].gt(0)&frame.holm_p_value.lt(.05)).sum()), audited_paths=len(paths))), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('config', 'controls', 'tracks', 'output'):
        parser.add_argument('--'+name, type=Path, required=True)
    run(parser.parse_args())
