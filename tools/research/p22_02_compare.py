"""Compare independent study financial artifacts, preserving failed attempts."""
import argparse
import json
from pathlib import Path

import pandas as pd


def replay_directory(root, candidate_id):
    matches = list((root / candidate_id).glob('local/' + candidate_id + '/**/study.json'))
    if len(matches) != 1:
        raise ValueError('one retained replay required: ' + candidate_id)
    return matches[0].parent


def compare(left, right, output, left_ledger='study-results.json',
            right_ledger='study-results.json'):
    reports = [json.loads((root / ledger).read_text(encoding='utf-8'))
               for root, ledger in ((left, left_ledger), (right, right_ledger))]
    candidates = [{r['candidate_id']: r for r in report['candidates']} for report in reports]
    if list(candidates[0]) != list(candidates[1]):
        raise ValueError('complete attempted families differ')
    results = []
    for name, a in candidates[0].items():
        b = candidates[1][name]
        if (a['configuration'], a['coordinates'], a['selectable'], a['status']) != (
                b['configuration'], b['coordinates'], b['selectable'], b['status']):
            raise ValueError('candidate declarations or outcomes differ: ' + name)
        record = dict(candidate_id=name, status=a['status'])
        if a['status'] == 'COMPLETED':
            paths = [replay_directory(root, name) for root in (left, right)]
            tables = []
            for table in ('nav', 'positions', 'trades', 'rejections', 'actions', 'execution_audit'):
                frames = [pd.read_parquet(path / (table + '.parquet')) for path in paths]
                pd.testing.assert_frame_equal(*frames, check_exact=True)
                tables.append(dict(name=table, rows=len(frames[0]), exact=True))
            for artifact in ('decision_receipts.jsonl', 'decisions.json'):
                if (paths[0] / artifact).exists():
                    if (paths[0] / artifact).read_bytes() != (paths[1] / artifact).read_bytes():
                        raise ValueError('decision/state receipts differ: ' + name)
            record['tables'] = tables
        else:
            record['reason'] = a.get('reason')
        results.append(record)
    completed = sum(record['status'] == 'COMPLETED' for record in results)
    result = dict(schema_version=1, comparison='independent sequential versus parallel Runner',
                  completed_candidates=completed,
                  ledgers=dict(left=left_ledger, right=right_ledger),
                  exact_financial_tables=True if completed else None, candidates=results)
    output.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('left', 'right', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--left-ledger', default='study-results.json')
    parser.add_argument('--right-ledger', default='study-results.json')
    compare(**vars(parser.parse_args()))
