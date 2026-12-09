"""Measure empty-inbox timer cold starts using isolated deployment state."""
import argparse
import json
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile
import time

CHILD = r'''
import json, os, sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
started = time.perf_counter()
from factorlab.integrations.binance_futures_trading import azure_strategy_deploy as deploy
original = deploy.subprocess.run
children = []
def delegated(command, **kwargs):
    assert command[:4] == ['runuser', '-u', 'factorlab-demo', '--']
    children.append(command[4:])
    # Only the isolated local fixture is used; no system service or account is invoked.
    return original(command[4:], **kwargs)
deploy.subprocess.run = delegated
result = deploy.drive(Path(sys.argv[2]), Path(sys.argv[3]), 'hot')
print(json.dumps(dict(event=result['event'], delegated_cold_starts=len(children),
                     import_and_drive_seconds=time.perf_counter()-started)))
'''


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source-root', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--runs', type=int, default=5)
    args = p.parse_args()
    sys.path.insert(0, str(args.source_root / 'src'))
    from factorlab.integrations.binance_futures_trading.strategy_deployment import DeploymentStore
    rows = []
    with tempfile.TemporaryDirectory(prefix='r06d-empty-inbox-') as temporary:
        root = Path(temporary)
        inbox = root / 'inbox'
        inbox.mkdir()
        store = DeploymentStore(root / 'strategy-deployment.sqlite3')
        store.close()
        import os
        env = dict(os.environ, PYTHONPATH=str(args.source_root / 'src'))
        for _ in range(args.runs):
            started = time.perf_counter()
            child = subprocess.run([sys.executable, '-c', CHILD, str(args.source_root / 'src'),
                                    str(root), str(inbox)], env=env, capture_output=True, text=True, check=True)
            row = json.loads(child.stdout)
            row['total_cold_seconds'] = time.perf_counter() - started
            rows.append(row)
    result = dict(platform=sys.platform, source_root=str(args.source_root), runs=rows,
                  parent_cold_starts=len(rows), delegated_cold_starts=sum(row['delegated_cold_starts'] for row in rows),
                  median_cold_seconds=statistics.median(row['total_cold_seconds'] for row in rows))
    args.output.write_text(json.dumps(result, indent=2) + '\n')


if __name__ == '__main__':
    main()
