"""Compare installed-package decisions across two runtimes without journal writes."""
import argparse
import json
from pathlib import Path
import sqlite3
import subprocess

from factorlab.trading.storage import decode, dumps
from factorlab.strategies.deployment_receipts import decode_receipt


REPLAY = r'''
import json
import sys
from factorlab.strategies.loader import LoadedStrategy
from factorlab.strategies.protocol import decision_payload
from factorlab.trading.storage import decode, dumps
request = decode(json.loads(sys.stdin.read()))
strategy = LoadedStrategy.from_strategy_package(request['package'], trusted=True)
try:
    results = [decision_payload(strategy.decide(case['event'], case['checkpoint']))
               for case in request['cases']]
    print(dumps(results))
finally:
    strategy.close()
'''


def compare(root, previous_python, replacement_python):
    database = root / 'deployments.sqlite3'
    results = []
    with sqlite3.connect(database.as_uri() + '?mode=ro', uri=True) as db:
        active = db.execute('SELECT instance_id,active FROM instance_deployment '
                            'WHERE active IS NOT NULL ORDER BY instance_id').fetchall()
        for owner, package_id in active:
            rows = db.execute('SELECT result FROM instance_decisions WHERE instance_id=? '
                              'AND version=? ORDER BY rowid DESC LIMIT 5',
                              (owner, package_id)).fetchall()[::-1]
            receipts = [decode_receipt(db, row[0]) for row in rows]
            cases = [dict(event=current['event'], checkpoint=prior['decision']['state'])
                     for prior, current in zip(receipts, receipts[1:])]
            if not cases:
                results.append(dict(instance_id=owner, package_id=package_id,
                    compared_decisions=0, status='INSUFFICIENT_COMMITTED_HISTORY',
                    committed_decisions=len(receipts)))
                continue
            request = dumps(dict(package=str(root / 'strategy-releases' / package_id), cases=cases))
            outputs = []
            for python in (previous_python, replacement_python):
                output = subprocess.check_output([str(python), '-I', '-c', REPLAY],
                    input=request, text=True, timeout=300)
                outputs.append(decode(json.loads(output)))
            expected = [receipt['decision'] for receipt in receipts[1:]]
            if outputs[0] != outputs[1]:
                raise ValueError('paired runtime decision mismatch: ' + owner)
            if outputs[0] != expected:
                raise ValueError('replayed decision differs from original receipt: ' + owner)
            results.append(dict(instance_id=owner, package_id=package_id,
                                compared_decisions=len(cases), decisions_equal=True,
                                checkpoints_equal=True, original_receipts_equal=True))
    return results


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True, type=Path)
    parser.add_argument('--previous-python', required=True, type=Path)
    parser.add_argument('--replacement-python', required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(args.root, args.previous_python, args.replacement_python), indent=2))
