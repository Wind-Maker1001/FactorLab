"""Describe frozen validation parameter neighborhoods without selecting on test outcomes."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'src'))
import pandas as pd
from factorlab.research.cross_sectional_checkpoint import load_completed


def run(args):
    definition = json.loads(args.config.read_text())
    candidates = {row['id']: row['parameters'] for row in definition['candidates']}
    records = []
    for path in sorted(args.results.glob('fold-*/economic-validation-lock.json')):
        lock = json.loads(path.read_text())
        completed, _ = load_completed(path.parent)
        for rank, selected in enumerate(lock['selected'], 1):
            parameters = candidates[selected['candidate']]
            neighbors = []
            for row in completed.values():
                if row['signal'] != selected['signal'] or row['candidate'] == selected['candidate']:
                    continue
                alternative = candidates[row['candidate']]
                changed = [key for key in parameters if parameters[key] != alternative[key]]
                if len(changed) != 1 or changed[0] == 'method':
                    continue
                neighbors.append(row)
                records.append(dict(fold=lock['fold']['id'], rank=rank, selected_id=selected['id'],
                    neighbor_id=row['id'], changed_parameter=changed[0],
                    selected_value=parameters[changed[0]], neighbor_value=alternative[changed[0]],
                    selected_validation_return=selected['net_return'],
                    neighbor_validation_return=row['net_return'], default=row['default'],
                    fully_liquidated=row['fully_liquidated']))
    args.output.mkdir(parents=True, exist_ok=False)
    frame = pd.DataFrame(records, columns=['fold', 'rank', 'selected_id', 'neighbor_id',
        'changed_parameter', 'selected_value', 'neighbor_value', 'selected_validation_return',
        'neighbor_validation_return', 'default', 'fully_liquidated'])
    frame.to_csv(args.output/'validation-neighbors.csv', index=False)
    summaries = []
    for (fold, rank), group in frame.groupby(['fold', 'rank']):
        valid = group.loc[~group.default & group.fully_liquidated]
        summaries.append(dict(fold=fold, validation_rank=int(rank), neighbors=len(group),
            valid_neighbors=len(valid), positive_valid_neighbors=int(valid.neighbor_validation_return.gt(0).sum()),
            median_valid_return=float(valid.neighbor_validation_return.median()) if len(valid) else None,
            minimum_valid_return=float(valid.neighbor_validation_return.min()) if len(valid) else None,
            selected_return=float(group.selected_validation_return.iloc[0])))
    (args.output/'summary.json').write_text(json.dumps(dict(neighborhoods=summaries,
        scope='VALIDATION_ONLY_ONE_PARAMETER_SAME_SIGNAL_AND_METHOD',
        interpretation='DESCRIPTIVE_SELECTION_SENSITIVITY_NOT_TEST_STABILITY_OR_PROMOTION'), indent=2))
    print(json.dumps(dict(neighborhoods=len(summaries), neighbor_comparisons=len(records))), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('config', 'results', 'output'):
        parser.add_argument('--'+name, type=Path, required=True)
    run(parser.parse_args())
