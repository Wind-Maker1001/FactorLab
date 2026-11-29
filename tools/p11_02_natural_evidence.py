"""Export natural-execution journals through SQLite read-only transactions."""
import argparse
from contextlib import closing
from dataclasses import asdict, is_dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from enum import Enum
import json
from pathlib import Path
import sqlite3

from factorlab.trading.portfolio_execution import PortfolioStore
from factorlab.trading.storage import decode


PRIVATE_FIELDS = {'account', 'account_id', 'account_number', 'api_key', 'secret_key',
                  'authorization', 'credential_file'}
TABLES = {
    'portfolio.sqlite3': (
        'capital_accounts', 'portfolio_allocations', 'capital_balances', 'capital_origins',
        'capital_instances', 'capital_limits', 'capital_symbol_limits', 'capital_events',
        'portfolio_claims', 'portfolio_plans', 'portfolio_orders', 'portfolio_confirmations',
        'portfolio_corporate_actions', 'portfolio_risk_config', 'portfolio_risk_nav'),
    'deployments.sqlite3': (
        'instance_deployment', 'instance_decisions', 'instance_dispatches',
        'instance_runtime_bindings', 'instance_runtime_admissions'),
}


def redact(value):
    if is_dataclass(value):
        return redact(asdict(value))
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (Decimal, datetime, date)):
        return str(value)
    if isinstance(value, dict):
        return {key: redact(item) for key, item in value.items()
                if key.lower() not in PRIVATE_FIELDS}
    if isinstance(value, (list, tuple)):
        return [redact(item) for item in value]
    return value


def json_value(value):
    """Retain typed receipt structure using the journal's own serialization."""
    return redact(value)


def table_rows(db, table):
    rows = []
    for row in db.execute('SELECT * FROM "' + table + '"'):
        item = dict(row)
        for key in ('payload', 'binding', 'checkpoint', 'result'):
            if key in item and item[key] is not None:
                item[key] = decode(json.loads(item[key]))
        rows.append(redact(item))
    return rows


def capital_state(db):
    # Do not invoke PortfolioStore.__init__: it performs schema migration writes.
    store = PortfolioStore.__new__(PortfolioStore)
    store.db = db
    result = []
    for account, strategy in db.execute('SELECT account,strategy FROM portfolio_allocations'):
        basis = store.allocation_basis(account, strategy)
        balance = store.capital_balance(account, strategy)
        cash = store.cash(account, strategy, reserve=False)
        available = store.cash(account, strategy, reserve=True)
        orders = [order for owner, order in store.account_orders(account) if owner == strategy]
        fees = sum((order['record'].snapshot.cumulative_fee for order in orders), Decimal(0))
        result.append(json_value(dict(strategy=strategy, initial_capital=basis['capital'],
            allocated_capital=store.allocation(account, strategy)['capital'],
            capital_in=balance[1], capital_out=balance[2], cash=cash,
            buy_reserved=cash - available, cash_after_buy_reservations=available,
            holdings=store.holdings(account, strategy), execution_fees=fees,
            orders=orders)))
    return result


def capture(root):
    result = dict(schema_version=1, evidence_kind='NATURAL_EXECUTION_READ_ONLY',
        capture_started_at=datetime.now(timezone.utc).isoformat(),
        health=redact(json.loads((root / 'health.json').read_text())), journals={})
    for name, tables in TABLES.items():
        with closing(sqlite3.connect((root / name).resolve().as_uri() + '?mode=ro', uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA query_only=ON')
            db.execute('BEGIN')
            result['journals'][name] = {table: table_rows(db, table) for table in tables}
            if name == 'portfolio.sqlite3':
                result['capital'] = capital_state(db)
    result['capture_completed_at'] = datetime.now(timezone.utc).isoformat()
    result['snapshot_scope'] = 'one read transaction per journal; health and journals have separate observation times'
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state-root', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(capture(args.state_root), indent=2))
