"""Measure owned Alpaca plan creation using existing offline HTTP fixtures."""
import argparse
from collections import Counter
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal as D
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory


def measure(execution, root, history_size):
    from factorlab.integrations.alpaca import AlpacaAdapter, AlpacaConfig, OrderNotFound, PaperHTTP
    from factorlab.integrations.alpaca.portfolio import AlpacaPortfolioAdapter
    from factorlab.trading.ledger_reducers import reduce_portfolio_event
    from test_alpaca_execution import Official, intent, order

    store = execution.PortfolioStore(root / 'portfolio.sqlite')
    official = Official()
    requests, locked, busy = [], [], []
    measuring = False

    def transport(method, path, params, body):
        if measuring:
            requests.append((method, path))
            locked.append(store.db.in_transaction)
            with closing(sqlite3.connect(root / 'portfolio.sqlite', timeout=0)) as contender:
                try:
                    contender.execute('BEGIN IMMEDIATE')
                except sqlite3.OperationalError as error:
                    if error.sqlite_errorcode != sqlite3.SQLITE_BUSY:
                        raise
                    busy.append(path)
                else:
                    contender.rollback()
        return official(method, path, params, body)

    adapter = AlpacaAdapter(PaperHTTP(AlpacaConfig('offline', 'offline'), transport=transport),
                            root / 'alpaca.sqlite')
    bridge = AlpacaPortfolioAdapter(adapter, store, order_not_found=OrderNotFound)
    now = datetime(2026, 11, 24, 15, tzinfo=timezone.utc)
    executor = execution.PortfolioExecutor(bridge, store, clock=lambda: now)

    class Writer:
        def resume(self):
            pass

        def submit(self, event, *, committed_at):
            with store.transaction():
                reduce_portfolio_event(store.db, event)

    history = [intent('history-' + str(i)) for i in range(history_size)]
    executor.create(account_id='account-one', strategy_id='history', strategy_version='1',
                    trading_session='day', weights={}, owned_symbols=['AAPL'], now=now,
                    direct_orders=[(item, D(100)) for item in history])
    for item in history:
        official.orders[item.client_order_id] = order(item.client_order_id, status='canceled')
    executor.reconcile('account-one', event_writer=Writer())
    new = replace(intent('next'), instrument_id='QQQ')
    measuring = True
    executor.create(account_id='account-one', strategy_id='next', strategy_version='1',
                    trading_session='day', weights={}, owned_symbols=['QQQ'], now=now,
                    direct_orders=[(new, D(100))], event_writer=Writer())
    measuring = False
    result = dict(canceled_history=history_size, http_requests=len(requests),
                  requests_by_endpoint={f'{method} {path}': count
                                        for (method, path), count in sorted(Counter(requests).items())},
                  http_requests_holding_portfolio_writer=sum(locked),
                  competing_writes_busy=len(busy), posts=official.posts)
    adapter.close()
    store.close()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline-source', required=True, type=Path)
    parser.add_argument('--history-size', type=int, default=3)
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[3]
    sys.path.insert(0, str(repo / 'tests' / 'integrations'))
    from factorlab.trading import portfolio_execution
    name = 'factorlab.trading._audit_r08_baseline'
    spec = importlib.util.spec_from_file_location(name, args.baseline_source)
    baseline = importlib.util.module_from_spec(spec)
    sys.modules[name] = baseline
    spec.loader.exec_module(baseline)
    with TemporaryDirectory(prefix='factorlab-r08-') as directory:
        root = Path(directory)
        (root / 'before').mkdir()
        (root / 'after').mkdir()
        results = dict(before=measure(baseline, root / 'before', args.history_size),
                       after=measure(portfolio_execution, root / 'after', args.history_size))
    print(json.dumps(results, indent=2))


if __name__ == '__main__':
    main()
