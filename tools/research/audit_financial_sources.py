"""Bounded local source inspection; run with Python -I outside evidence folders."""
import argparse
import json
from pathlib import Path

import pyarrow.parquet as pq


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--parquet', type=Path, required=True)
    parser.add_argument('--actions', type=Path, required=True)
    args = parser.parse_args()
    rows = next(pq.ParquetFile(args.parquet).iter_batches(batch_size=3)).to_pylist()
    pages = json.loads(args.actions.read_text(encoding='utf-8'))
    groups = {}
    for page in pages:
        for kind, events in page['data']['corporate_actions'].items():
            groups.setdefault(kind, []).extend(events)
    actions = {}
    for kind, events in groups.items():
        dates = [e[k] for e in events for k in ('ex_date', 'effective_date') if k in e]
        actions[kind] = {'count': len(events), 'fields': sorted(set().union(*(e.keys() for e in events))),
                         'symbols': sorted({e.get('symbol', e.get('acquirer_symbol')) for e in events}),
                         'first_effective_date': min(dates), 'last_effective_date': max(dates)}
    result = {'parquet': str(args.parquet), 'sample_rows': rows,
              'sample_only': True,
              'sample_nominal_aliases_equal': all(r[k] == r['raw_' + k] for r in rows for k in ('open', 'high', 'low', 'close', 'volume')),
              'sample_complete': all(r['complete'] for r in rows),
              'sample_received_after_close': all(r['received_at'] > r['closed_at'] for r in rows),
              'actions': str(args.actions), 'action_groups': actions,
              'received_at': [p['received_at'] for p in pages],
              'next_page_tokens': [p['data'].get('next_page_token') for p in pages]}
    print(json.dumps(result, default=str, indent=2))


if __name__ == '__main__':
    main()
