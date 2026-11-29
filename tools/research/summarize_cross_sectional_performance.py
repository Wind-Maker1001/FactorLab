"""Summarize completed identity reuse and measured worker service times."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'src'))
import numpy as np
from factorlab.research.cross_sectional_checkpoint import load_completed


def run(args):
    rows = []
    for root in sorted(args.results.glob('fold-*')):
        manifest = json.loads((root/'parallel-task-manifest.json').read_text())
        completed, fragments = load_completed(root)
        dispatched = {task['members'][0]['id'] for task in manifest['tasks']}
        timings = [r['timing'] for r in completed.values()
                   if r['id'] in dispatched and 'timing' in r and 'equivalent_to' not in r]
        service = [r['replay_seconds'] for r in timings]
        loading = [r['load_seconds'] for r in timings]
        rows.append(dict(fold=root.name, original_identities=manifest['original_candidates'],
            completed_identities=len(completed), unique_targets=manifest['unique_targets'],
            exact_target_duplicate_fraction=1-manifest['unique_targets']/manifest['original_candidates'],
            recovery_completed_identities=manifest['completed_candidates'],
            dispatched_unique_replays=manifest['remaining_unique_replays'],
            journal_tail_bytes=sum(len(v) for v in fragments.values()),
            timed_records=len(timings), replay_service_seconds_sum=float(sum(service)),
            replay_service_seconds_median=float(np.median(service)) if service else None,
            replay_service_seconds_p90=float(np.quantile(service, .9)) if service else None,
            load_service_seconds_sum=float(sum(loading))))
    result = dict(folds=rows, completed_identities=sum(r['completed_identities'] for r in rows),
        original_identities=sum(r['original_identities'] for r in rows),
        unique_targets=sum(r['unique_targets'] for r in rows),
        timing_scope='WORKER_SERVICE_TIMES_NOT_FOLD_WALL_TIME; PRESERVED_SERIAL_RECORDS_HAVE_NO_TIMING',
        remaining_validation_identities=sum(r['original_identities']-r['completed_identities'] for r in rows))
    args.output.write_text(json.dumps(result, indent=2))
    print(json.dumps({k: v for k, v in result.items() if k != 'folds'}), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--results', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    run(parser.parse_args())
