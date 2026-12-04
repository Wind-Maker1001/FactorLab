"""Compare installed original-package runtime endpoints without account access."""
import argparse
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

from tools.migrate_p16_01_binance_recovery import policy_probe
from factorlab.strategies.deployment_receipts import decode_receipt


REPLAY = r'''
import json,sys
sys.path.insert(0,sys.argv[1])
from factorlab.strategies.loader import LoadedStrategy
from factorlab.strategies.protocol import decision_payload
from factorlab.trading.storage import decode,dumps
request=decode(json.loads(sys.stdin.read()))
strategy=LoadedStrategy.from_strategy_package(request['package'],trusted=True,demo_validation=True)
try:
    from factorlab.strategies.confirmation_replay import terminal_confirmation
    results=[]
    for row in request['vectors']:
        if terminal_confirmation(row['event']) is not None:
            continue
        results.append(decision_payload(strategy.decide(row['event'],row['state'])))
    if not results:
        raise ValueError('non-terminal frozen strategy replay required')
    print(dumps(results))
finally:
    strategy.close()
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state-root', type=Path, required=True)
    parser.add_argument('--previous-source', type=Path, required=True)
    parser.add_argument('--replacement-source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    from factorlab.trading.storage import decode, dumps

    root = args.state_root.resolve(strict=True)
    db = sqlite3.connect((root / 'strategy-deployment.sqlite3').as_uri() + '?mode=ro', uri=True)
    result = dict(qualification='P16_02_SIGNED_FUTURES_ACCOUNTING', population={}, packages={})
    try:
        for owner, package_id in db.execute(
                'SELECT instance_id,active FROM instance_deployment WHERE active IS NOT NULL ORDER BY instance_id'):
            result['population'][owner] = package_id
            package = root / 'strategy-releases' / package_id
            old, oc = policy_probe(sys.executable, package, demo_validation=True,
                                   source_root=args.previous_source)
            new, nc = policy_probe(sys.executable, package, demo_validation=True,
                                   source_root=args.replacement_source)
            rows = list(db.execute('SELECT result FROM instance_decisions WHERE instance_id=? '
                                   'AND version=? ORDER BY rowid', (owner, package_id)))
            vectors = []
            state = {}
            for raw, in rows:
                receipt = decode_receipt(db, raw)
                from factorlab.strategies.confirmation_replay import terminal_confirmation
                if terminal_confirmation(receipt['event']) is None:
                    vectors.append(dict(event=receipt['event'], state=state))
                state = receipt['decision']['state']
            vectors = vectors[-6:]
            if not vectors:
                raise ValueError('original-package frozen replay evidence required')
            request = dumps(dict(package=str(package), vectors=vectors)).encode()
            outputs = [subprocess.check_output([sys.executable, '-I', '-c', REPLAY, str(source)],
                                               input=request, timeout=300)
                       for source in (args.previous_source, args.replacement_source)]
            if outputs[0] != outputs[1]:
                raise ValueError('original frozen strategy decisions differ: ' + owner)
            result['packages'][package_id] = dict(
                previous_closure=sorted(oc), replacement_closure=sorted(nc),
                source_pairs={name: dict(previous=old['sources'].get(name),
                                         replacement=new['sources'].get(name))
                              for name in sorted(old['sources'].keys() | new['sources'].keys())
                              if old['sources'].get(name) != new['sources'].get(name)},
                dependencies_equal=old['dependencies'] == new['dependencies'],
                interpreter_equal=old['interpreter'] == new['interpreter'],
                frozen_replay_count=len(vectors), frozen_replay_equal=True)
        with args.output.open('x') as stream:
            json.dump(result, stream, indent=2)
        print(json.dumps(dict(output=str(args.output), population=result['population'])))
    finally:
        db.close()


if __name__ == '__main__':
    main()
