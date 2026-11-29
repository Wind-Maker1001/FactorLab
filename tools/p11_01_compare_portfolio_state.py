"""Compare economic projections of one frozen installed SQLite snapshot across runtimes."""
import argparse
import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile

from factorlab.trading.storage import decode, dumps


PROJECTION = r'''
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from factorlab.trading.portfolio_execution import PortfolioStore
from factorlab.trading.storage import dumps
with tempfile.TemporaryDirectory(prefix='p11-state-') as directory:
    copied = Path(directory) / 'portfolio.sqlite3'
    with sqlite3.connect(Path(sys.argv[1]).as_uri()+'?mode=ro',uri=True) as source:
        with sqlite3.connect(copied) as destination:
            source.backup(destination)
    store = PortfolioStore(copied)
    try:
        owners = store.db.execute('SELECT account,strategy FROM portfolio_allocations ORDER BY account,strategy').fetchall()
        result = []
        for account,owner in owners:
            orders = store.account_orders(account)
            result.append(dict(owner=owner,cash=store.cash(account,owner),
                unreserved_cash=store.cash(account,owner,reserve=False),
                holdings=store.holdings(account,owner),capital=store.capital_balance(account,owner),
                allocation=store.allocation_basis(account,owner),
                orders=[order for strategy,order in orders if strategy==owner]))
        print(dumps(result))
    finally:
        store.close()
'''


def compare(database, previous_python, replacement_python):
    with tempfile.TemporaryDirectory(prefix='p11-frozen-') as directory:
        snapshot = Path(directory) / 'portfolio.sqlite3'
        with sqlite3.connect(database.as_uri() + '?mode=ro', uri=True) as source:
            with sqlite3.connect(snapshot) as destination:
                source.backup(destination)
        results = [decode(json.loads(subprocess.check_output(
            [str(python), '-I', '-c', PROJECTION, str(snapshot)], text=True, timeout=300)))
            for python in (previous_python, replacement_python)]
        if results[0] != results[1]:
            raise ValueError('installed portfolio economic projection changed across runtimes')
        return dict(source='FROZEN_INSTALLED_SQLITE_SNAPSHOT', economic_projections_equal=True,
            instances=[dict(instance_id=row['owner'],cash=str(row['cash']),
                unreserved_cash=str(row['unreserved_cash']),owned_symbols=len(row['holdings']),
                orders=len(row['orders'])) for row in results[0]], official_network_requests=0)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database',required=True,type=Path)
    parser.add_argument('--previous-python',required=True,type=Path)
    parser.add_argument('--replacement-python',required=True,type=Path)
    args=parser.parse_args()
    print(json.dumps(compare(args.database,args.previous_python,args.replacement_python),indent=2))
