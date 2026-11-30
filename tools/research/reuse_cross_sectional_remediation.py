"""Reuse independently audited paths only when complete targets and inputs match."""
import argparse
import json
from pathlib import Path
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'src'))
import numpy as np
from factorlab.dataset.identity import file_hash
from factorlab.research.cross_sectional_checkpoint import load_completed
from factorlab.research.cross_sectional_remediation import _commit


def read(path):
    return json.loads(path.read_text())


def run(previous, current):
    old, new = read(previous/'impact-manifest.json'), read(current/'impact-manifest.json')
    if any(old[k] != new[k] for k in ('data', 'definition_path', 'factor_root', 'original_root', 'symbols')):
        raise ValueError('reuse input roots or symbols differ')
    old_binding, new_binding = read(previous/'input-binding.json'), read(current/'input-binding.json')
    for path, digest in old_binding.items():
        name = Path(path).name
        if name in ('cross_sectional_portfolios.py', 'cross_sectional_economics.py',
                    'complete_cross_sectional_remediation.py'):
            continue
        if path not in new_binding or new_binding[path] != digest:
            raise ValueError('reuse changes economic input: '+path)
    # Economics changes since the first replay only extend source provenance;
    # broker execution remains pinned and identical, including adverse funding.
    executor = next(p for p in old_binding if Path(p).name == 'multi_mechanism_execution.py')
    if file_hash(Path(executor)) != old_binding[executor]:
        raise ValueError('reuse changes account executor')
    records, copies = 0, 0
    receipt = []
    for fold in new['folds']:
        identity = fold['fold']['id']
        source = previous/'replay'/identity
        destination = current/'replay'/identity
        destination.mkdir(parents=True, exist_ok=True)
        completed, fragments = load_completed(source)
        if fragments:
            raise ValueError('prior replay has interrupted records')
        prior_fold = next(f for f in old['folds'] if f['fold']['id'] == identity)
        prior_members = {m['id']: m for m in prior_fold['members']}
        reused = []
        for member in fold['members']:
            prior = prior_members[member['id']]
            if member['new_key'] != prior['new_key'] or member['id'] not in completed:
                continue
            a = previous/identity/'new'/(prior['new_key']+'.npy')
            b = current/identity/'new'/(member['new_key']+'.npy')
            if not np.array_equal(np.load(a, mmap_mode='r'), np.load(b, mmap_mode='r')):
                raise ValueError('target key equality differs from target values')
            row = dict(completed[member['id']], reuse_previous_supplement=str(previous))
            reused.append(row)
            receipt.append(dict(fold=identity, id=member['id'], key=member['new_key']))
            for relative in (Path('validation')/member['new_key'], Path('test')/member['new_key']):
                original = source/relative
                target = destination/relative
                if original.exists() and not target.exists():
                    shutil.copytree(original, target)
                    copies += 1
        _commit(destination, reused)
        records += len(reused)
    (current/'prior-path-reuse.json').write_text(json.dumps(dict(previous=str(previous),
        reused_validation_identities=records, copied_capture_groups=copies,
        unchanged_account_executor=old_binding[executor], identities=receipt), indent=2)+'\n')
    print(json.dumps(dict(reused_validation_identities=records, copied_capture_groups=copies)), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--previous', type=Path, required=True)
    parser.add_argument('--current', type=Path, required=True)
    args = parser.parse_args()
    run(args.previous, args.current)
