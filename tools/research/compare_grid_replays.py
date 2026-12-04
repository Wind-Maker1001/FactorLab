"""Compare full financial replay receipts, excluding performance measurements."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path

import pandas as pd


def compare(before, after, *, audit=False, order_events=False):
    csv_names = ['daily.csv', 'fills.csv', 'events.csv']
    json_names = []
    if audit:
        csv_names += ['hourly.csv', 'funding.csv']
        json_names += ['account-audit.json']
    if order_events:
        json_names += ['order-events.json']
    receipts = []
    for name in csv_names:
        left, right = pd.read_csv(before / name), pd.read_csv(after / name)
        pd.testing.assert_frame_equal(left, right, check_exact=True)
        receipts.append(dict(file=name, rows=len(left), identical=True))
    for name in json_names:
        left = json.loads((before / name).read_text())
        right = json.loads((after / name).read_text())
        if left != right:
            raise AssertionError(f'financial audit differs: {name}')
        receipts.append(dict(file=name, identical=True))
    left = json.loads((before / 'measurement.json').read_text())
    right = json.loads((after / 'measurement.json').read_text())
    if left['metrics'] != right['metrics']:
        raise AssertionError('financial metrics differ')
    result = dict(identical=True, receipts=receipts, metrics=right['metrics'],
        baseline_seconds=left['wall_seconds'], optimized_seconds=right['wall_seconds'],
        speedup=left['wall_seconds']/right['wall_seconds'])
    if audit:
        account = json.loads((after / 'account-audit.json').read_text())
        result.update(orders=len(account['orders']), cancellations=len(account['lifecycle']),
                      risk_events=len(account['risk']))
    if order_events:
        reports = json.loads((after / 'order-events.json').read_text())
        result['order_status_counts'] = dict(Counter(event['status'] for event in reports))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('before', type=Path)
    parser.add_argument('after', type=Path)
    parser.add_argument('--audit', action='store_true')
    parser.add_argument('--order-events', action='store_true')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        result = compare(args.before, args.after, audit=args.audit, order_events=args.order_events)
    except Exception as error:
        with args.output.open('x', encoding='utf-8') as output:
            json.dump(dict(identical=False, error=f'{type(error).__name__}: {error}'), output, indent=2)
        raise
    with args.output.open('x', encoding='utf-8') as output:
        json.dump(result, output, indent=2)
        output.write('\n')
    print(json.dumps(result), flush=True)


if __name__ == '__main__':
    main()
