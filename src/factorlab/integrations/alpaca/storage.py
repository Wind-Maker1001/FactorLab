"""Durable external-order identities and activity ledger, independent of local matching."""
from contextlib import contextmanager
from datetime import timezone
from decimal import Decimal
import json
import sqlite3

from factorlab.trading.storage import dumps, decode
from .models import instant


_CLOSED = {'filled', 'canceled', 'expired', 'rejected', 'replaced'}


def _time(value):
    return (instant(value) if isinstance(value, str) else value).astimezone(timezone.utc).isoformat(timespec='microseconds')


def reduce_alpaca_event(db, event):
    """Apply original adapter admission and its original submission window."""
    if event['kind'] != 'PORTFOLIO_ORDER_ATTEMPT_RECORDED':
        raise ValueError('unsupported Alpaca ledger event')
    dispatch = event['dispatch']
    if dispatch['domain'] != 'alpaca':
        raise ValueError('unsupported dispatch domain')
    db.execute('INSERT INTO alpaca_orders (client_id,intent,payload,uncertain,reservation) VALUES (?,?,NULL,1,?)',
               (dispatch['client_order_id'], dispatch['intent'], dispatch['reservation']))
    db.execute('INSERT OR REPLACE INTO alpaca_meta VALUES (?,?)',
               ('submissions', json.dumps(dispatch['submissions'])))


class AlpacaStore:
    def __init__(self, path):
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS alpaca_meta (key TEXT PRIMARY KEY, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS alpaca_orders (
                client_id TEXT PRIMARY KEY, intent TEXT NOT NULL, payload TEXT,
                uncertain INTEGER NOT NULL, reservation TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS alpaca_activities (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
        ''')
        self._migrate()

    def _migrate(self):
        if self.get('indexed-recovery-v1') is not None:
            return
        with self.transaction():
            if self.get('indexed-recovery-v1') is not None:
                return
            for table, columns in (
                ('alpaca_orders', {'exchange_id': 'TEXT', 'active': 'INTEGER NOT NULL DEFAULT 1',
                                   'needs_reconcile': 'INTEGER NOT NULL DEFAULT 1'}),
                ('alpaca_activities', {'order_id': 'TEXT', 'transaction_time': 'TEXT'}),
            ):
                existing = {row[1] for row in self.db.execute('PRAGMA table_info(' + table + ')')}
                for name, definition in columns.items():
                    if name not in existing:
                        self.db.execute(f'ALTER TABLE {table} ADD COLUMN {name} {definition}')
            self.db.execute('CREATE INDEX IF NOT EXISTS alpaca_activity_order ON alpaca_activities(order_id,id)')
            self.db.execute('CREATE INDEX IF NOT EXISTS alpaca_activity_time ON alpaca_activities(transaction_time,id)')
            self.db.execute('CREATE UNIQUE INDEX IF NOT EXISTS alpaca_exchange_order ON alpaca_orders(exchange_id)')
            self.db.execute('CREATE INDEX IF NOT EXISTS alpaca_active ON alpaca_orders(client_id) WHERE active=1 OR uncertain=1')
            self.db.execute('CREATE INDEX IF NOT EXISTS alpaca_pending ON alpaca_orders(client_id) WHERE active=1 OR uncertain=1 OR needs_reconcile=1')
            self.db.execute("CREATE INDEX IF NOT EXISTS alpaca_pending_fill ON alpaca_meta(key) WHERE key GLOB 'activity-total:*' AND json_extract(payload,'$.pending')=1")
            cursor = self.db.execute('SELECT client_id,payload,uncertain FROM alpaca_orders')
            while rows := cursor.fetchmany(100):
                for key, payload, uncertain in rows:
                    row = json.loads(payload) if payload else None
                    self.db.execute('UPDATE alpaca_orders SET exchange_id=?,active=? WHERE client_id=?',
                                    (row['id'] if row else None,
                                     int(row is None or row['status'] not in _CLOSED), key))
            cursor = self.db.execute('SELECT id,payload FROM alpaca_activities')
            while rows := cursor.fetchmany(100):
                for key, payload in rows:
                    row = json.loads(payload)
                    self.db.execute('UPDATE alpaca_activities SET order_id=?,transaction_time=? WHERE id=?',
                                    (row['order_id'], _time(row['transaction_time']) if 'transaction_time' in row else None, key))
                    self._add_total(row)
            self.put('indexed-recovery-v1', True)

    @contextmanager
    def transaction(self):
        self.db.execute('BEGIN IMMEDIATE')
        try:
            yield
            self.db.execute('COMMIT')
        except BaseException as primary:
            try:
                if self.db.in_transaction:
                    self.db.execute('ROLLBACK')
            except sqlite3.DatabaseError as cleanup:
                primary.add_note('Alpaca rollback failed: ' + type(cleanup).__name__)
            raise

    def get(self, key):
        row = self.db.execute('SELECT payload FROM alpaca_meta WHERE key=?', (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, key, payload):
        self.db.execute('INSERT OR REPLACE INTO alpaca_meta VALUES (?,?)', (key, json.dumps(payload)))

    def order(self, client_id):
        row = self.db.execute('SELECT intent,payload,uncertain,reservation FROM alpaca_orders WHERE client_id=?',
                              (client_id,)).fetchone()
        return (decode(json.loads(row[0])), json.loads(row[1]) if row[1] else None, bool(row[2]), row[3]) if row else None

    def iter_orders(self, *, pending=False, active=False):
        where = (' WHERE active=1 OR uncertain=1 OR needs_reconcile=1' if pending else
                 ' WHERE active=1 OR uncertain=1' if active else '')
        for key, in self.db.execute('SELECT client_id FROM alpaca_orders' + where):
            yield key, self.order(key)

    def orders(self, *, pending=False):
        return list(self.iter_orders(pending=pending))

    def active_orders(self):
        return list(self.iter_orders(active=True))

    def order_by_exchange(self, order_id):
        row = self.db.execute('SELECT client_id FROM alpaca_orders WHERE exchange_id=?', (order_id,)).fetchone()
        return (row[0], self.order(row[0])) if row else None

    def admit(self, intent, reservation):
        self.db.execute('INSERT INTO alpaca_orders (client_id,intent,payload,uncertain,reservation) VALUES (?,?,NULL,1,?)',
                        (intent.client_order_id, dumps(intent), str(reservation)))

    def save_order(self, client_id, payload, *, uncertain=False):
        self.db.execute('UPDATE alpaca_orders SET payload=?,uncertain=?,exchange_id=?,active=?,needs_reconcile=1 WHERE client_id=?',
                        (json.dumps(payload), int(uncertain), payload['id'],
                         int(payload['status'] not in _CLOSED), client_id))

    def uncertain(self, client_id):
        self.db.execute('UPDATE alpaca_orders SET uncertain=1,needs_reconcile=1 WHERE client_id=?', (client_id,))

    def mark_reconciled(self, client_id, complete):
        self.db.execute('UPDATE alpaca_orders SET needs_reconcile=? WHERE client_id=?', (int(not complete), client_id))
        if complete:
            row = self.db.execute('SELECT exchange_id FROM alpaca_orders WHERE client_id=?', (client_id,)).fetchone()
            total = self.get('activity-total:' + row[0]) if row[0] else None
            if total is not None:
                total['pending'] = False
                self.put('activity-total:' + row[0], total)

    def _add_total(self, row):
        key = 'activity-total:' + row['order_id']
        total = self.get(key) or {'quantity': '0', 'amount': '0'}
        quantity = Decimal(row['qty'])
        self.put(key, {'quantity': str(Decimal(total['quantity']) + quantity),
                       'amount': str(Decimal(total['amount']) + quantity * Decimal(row['price'])), 'pending': True})
        self.db.execute('UPDATE alpaca_orders SET needs_reconcile=1 WHERE exchange_id=?', (row['order_id'],))

    def activity_totals(self, order_id):
        total = self.get('activity-total:' + order_id)
        return (Decimal(total['quantity']), Decimal(total['amount'])) if total else (Decimal(0), Decimal(0))

    def pending_activity_orders(self):
        for key, in self.db.execute("SELECT key FROM alpaca_meta WHERE key GLOB 'activity-total:*' AND json_extract(payload,'$.pending')=1"):
            yield key.removeprefix('activity-total:')

    def activity(self, row):
        payload = json.dumps(row, sort_keys=True)
        old = self.db.execute('SELECT payload FROM alpaca_activities WHERE id=?', (row['id'],)).fetchone()
        if old:
            if old[0] != payload:
                raise ValueError('official activity identity changed')
            return False
        self.db.execute('SAVEPOINT alpaca_fill')
        try:
            self.db.execute('INSERT INTO alpaca_activities (id,payload,order_id,transaction_time) VALUES (?,?,?,?)',
                            (row['id'], payload, row['order_id'], _time(row['transaction_time']) if 'transaction_time' in row else None))
            self._add_total(row)
            self.db.execute('RELEASE alpaca_fill')
        except BaseException:
            self.db.execute('ROLLBACK TO alpaca_fill')
            self.db.execute('RELEASE alpaca_fill')
            raise
        return True

    def iter_activities(self, *, order_id=None, start=None, end=None):
        clauses, values = [], []
        for clause, value in (('order_id=?', order_id), ('transaction_time>=?', start), ('transaction_time<?', end)):
            if value is not None:
                clauses.append(clause)
                values.append(_time(value) if clause.startswith('transaction_time') else value)
        where = ' WHERE ' + ' AND '.join(clauses) if clauses else ''
        for row in self.db.execute('SELECT payload FROM alpaca_activities' + where + ' ORDER BY id', values):
            yield json.loads(row[0])

    def activity_changes(self, checkpoint=None):
        """Return a finite ingestion frontier and affected original order identities.

        A checkpoint includes its immutable fill ID so restoring an older broker
        journal cannot make an independent consumer silently skip replacement rows.
        """
        after = 0
        if checkpoint is not None:
            saved = self.db.execute('SELECT id FROM alpaca_activities WHERE rowid=?',
                                    (checkpoint['rowid'],)).fetchone()
            if saved is not None and saved[0] == checkpoint['id']:
                after = checkpoint['rowid']
        last = self.db.execute('SELECT rowid,id FROM alpaca_activities ORDER BY rowid DESC LIMIT 1').fetchone()
        frontier = None if last is None else dict(rowid=last[0], id=last[1])
        end = last[0] if last is not None else 0
        rows = self.db.execute('''SELECT DISTINCT o.client_id FROM alpaca_activities a
            JOIN alpaca_orders o ON o.exchange_id=a.order_id
            WHERE a.rowid>? AND a.rowid<=?''', (after, end))
        return frontier, (row[0] for row in rows)

    def activities(self, **filters):
        return tuple(self.iter_activities(**filters))

    def close(self):
        self.db.close()
