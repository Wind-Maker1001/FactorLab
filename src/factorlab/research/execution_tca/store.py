"""Read-only projections of existing PaperStore and portfolio confirmations."""
from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
import tempfile

from factorlab.trading.storage import decode
from .core import Context, Observation, analyze_order


@contextmanager
def readonly(path):
    db = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)
    try:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        yield db
    finally:
        db.close()


def check_row_budget(db, table, max_bytes):
    """Check source-side sizes before transferring any payload into Python."""
    if db.execute(f'SELECT 1 FROM {table} WHERE length(CAST(payload AS BLOB))>? LIMIT 1', (max_bytes,)).fetchone():
        raise ValueError(f'{table} row exceeds analysis byte budget')


def analyze_store(path, context: Context, *, contexts=None, max_events=10000,
                  max_snapshot_bytes=32 * 1024 * 1024, max_row_bytes=8 * 1024 * 1024):
    """Yield one order at a time; disk index avoids an order × events scan.

    Explicit contexts are keyed by client ID and must cite historical evidence.
    Reservation prices and current snapshot quotes are deliberately not benchmarks.
    PaperStore account identity is supplied from its acquisition receipt. Portfolio
    account/strategy identity is read from the owning plan instead.
    """
    contexts = contexts or {}
    with readonly(path) as source, tempfile.TemporaryDirectory(prefix='factorlab-tca-') as directory:
        with closing(sqlite3.connect(str(Path(directory) / 'projection.sqlite'))) as stage:
            stage.executescript('''
                PRAGMA cache_size=-4096;
                PRAGMA temp_store=FILE;
                CREATE TABLE orders (id TEXT PRIMARY KEY, payload TEXT, account TEXT, strategy TEXT, allocation TEXT);
                CREATE TABLE confirmations (id TEXT PRIMARY KEY, order_id TEXT, payload TEXT);
                CREATE INDEX confirmations_order ON confirmations(order_id);
            ''')
            tables = {row[0] for row in source.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if 'portfolio_orders' in tables:
                check_row_budget(source, 'portfolio_orders', max_row_bytes)
                check_row_budget(source, 'portfolio_confirmations', max_row_bytes)
                for identity, payload, account, strategy, plan in source.execute(
                        'SELECT o.id,o.payload,p.account,p.strategy,o.plan FROM portfolio_orders o '
                        'JOIN portfolio_plans p ON p.id=o.plan ORDER BY o.rowid'):
                    stage.execute('INSERT INTO orders VALUES(?,?,?,?,?)', (identity, payload, account, strategy, plan))
                event_rows = source.execute('SELECT account,event,payload FROM portfolio_confirmations ORDER BY rowid')
                for account, identity, payload in event_rows:
                    event = decode(json.loads(payload))
                    # Portfolio confirmation identity is account-scoped.
                    key = json.dumps([account, identity])
                    stage.execute('INSERT INTO confirmations VALUES(?,?,?)', (key, event.client_order_id, payload))
            else:
                incremental = 'snapshot_records' in tables
                if incremental:
                    check_row_budget(source, 'snapshot_records', max_row_bytes)
                    orders = source.execute("SELECT identity,payload FROM snapshot_records WHERE kind='orders' ORDER BY ordinal")
                    for identity, payload in orders:
                        pair = json.loads(payload)
                        stage.execute('INSERT INTO orders VALUES(?,?,?,?,?)',
                                      (identity, json.dumps(pair[1]), context.account, context.strategy, context.allocation))
                    events = source.execute("SELECT payload FROM snapshot_records WHERE kind='confirmations' ORDER BY ordinal")
                    payloads = (json.dumps(json.loads(row[0])[1]) for row in events)
                else:
                    size = source.execute('SELECT length(CAST(payload AS BLOB)) FROM snapshot WHERE id=1').fetchone()
                    if size is not None and size[0] > max_snapshot_bytes:
                        raise ValueError('legacy snapshot exceeds analysis byte budget')
                    for identity, payload in source.execute(
                            "SELECT json_extract(value,'$[0]'),json_extract(value,'$[1]') "
                            "FROM snapshot,json_each(snapshot.payload,'$.fields.orders.map') WHERE snapshot.id=1"):
                        stage.execute('INSERT INTO orders VALUES(?,?,?,?,?)',
                                      (identity, payload, context.account, context.strategy, context.allocation))
                    payloads = (row[0] for row in source.execute(
                        "SELECT json_extract(value,'$[1]') FROM snapshot,"
                        "json_each(snapshot.payload,'$.fields.confirmations.map') WHERE snapshot.id=1"))
                for payload in payloads:
                    event = decode(json.loads(payload))
                    stage.execute('INSERT INTO confirmations VALUES(?,?,?)',
                                  (event.event_id, event.client_order_id, payload))
            stage.commit()
            orphan = stage.execute('SELECT c.id FROM confirmations c LEFT JOIN orders o ON o.id=c.order_id '
                                   'WHERE o.id IS NULL LIMIT 1').fetchone()
            if orphan:
                raise ValueError('confirmation has no original order intent')
            for identity, payload, account, strategy, allocation in stage.execute('SELECT * FROM orders ORDER BY rowid'):
                original = decode(json.loads(payload))
                record = original['record'] if isinstance(original, dict) else original
                selected = contexts.get(identity, context)
                selected = replace(selected, account=account, strategy=strategy,
                                   allocation=selected.allocation if 'portfolio_orders' in tables else allocation)
                observations = (Observation(decode(json.loads(row[0]))) for row in stage.execute(
                    'SELECT payload FROM confirmations WHERE order_id=? ORDER BY rowid', (identity,)))
                result = analyze_order(record.snapshot.intent, observations, selected, max_events=max_events)
                snapshot = record.snapshot
                if result['unique_confirmation_count'] and (
                        result['filled_quantity'] != snapshot.cumulative_filled_quantity or
                        result['fee'] != snapshot.cumulative_fee):
                    raise ValueError('confirmation aggregate does not reconcile with order snapshot')
                result['snapshot_quantity_and_fee_reconciled'] = bool(result['unique_confirmation_count'])
                result['snapshot_status'] = snapshot.status.value
                result['snapshot_reconciliation_required'] = snapshot.reconcile_required
                yield result
