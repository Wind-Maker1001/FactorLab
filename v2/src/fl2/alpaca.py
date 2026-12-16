"""Cash equities: whole shares, activity IDs and opaque account pagination."""
import json
from decimal import Decimal as D
from uuid import uuid4

from .amounts import ledger_context, money, settle


class Alpaca:
    unit = D(1)
    leverage = 1
    minimum = 0
    tick = D('.01')

    def __init__(self, db):
        self.db = db
        db.executescript('''
            CREATE TABLE IF NOT EXISTS equities(client TEXT UNIQUE, id TEXT PRIMARY KEY,
                symbol TEXT, status TEXT, body TEXT);
            CREATE INDEX IF NOT EXISTS equity_open ON equities(status);
            CREATE TABLE IF NOT EXISTS activities(id TEXT UNIQUE, body TEXT);
        ''')

    @ledger_context()
    def submit(self, oid, o, now):
        if o['tif'] not in ('DAY', 'GTC', 'IOC') or D(o['limit']) % self.tick:
            raise ValueError('equity order terms')
        remote = str(uuid4())
        self.db.execute('INSERT INTO equities VALUES(?,?,?,?,?)',
                        (oid, remote, o['symbol'], 'new', json.dumps(o)))
        return remote

    def lookup(self, client, order):
        return self.query(client)

    def query(self, client):
        row = self.db.execute('SELECT id,status,body FROM equities WHERE client=?', (client,)).fetchone()
        if row:
            return dict(id=row[0], status=row[1], filled_qty=str(json.loads(row[2])['filled']))

    def live(self):
        for oid, remote, raw in self.db.execute(
                "SELECT client,id,body FROM equities WHERE status IN ('new','partially_filled') ORDER BY rowid"):
            yield oid, remote, json.loads(raw)

    def update(self, remote, o, reason=None):
        status = reason or ('filled' if not o['qty'] else 'partially_filled')
        self.db.execute('UPDATE equities SET status=?,body=? WHERE id=?', (status, json.dumps(o), remote))

    def execution(self, remote, symbol, qty, price, now):
        key = str(uuid4())
        activity = dict(activity_type='FILL', order_id=remote, symbol=symbol, qty=str(abs(qty)),
                        side='buy' if qty > 0 else 'sell', price=str(price), transaction_time=now)
        self.db.execute('INSERT INTO activities VALUES(?,?)', (key, json.dumps(activity)))
        return key

    def history(self, token=None, limit=100):
        rows = self.db.execute('''SELECT id,body FROM activities WHERE rowid>
            coalesce((SELECT rowid FROM activities WHERE id=?),0) ORDER BY rowid LIMIT ?''', (token, limit))
        return [dict(id=key, **json.loads(body)) for key, body in rows]

    @staticmethod
    @ledger_context()
    def post(account, symbol, qty, price, event):
        amount = qty * price
        account.cost[symbol], _ = settle(account.position(symbol), account.cost.get(symbol, D(0)), qty, price)
        account.cash -= amount
        if qty < 0 and event.get('settle_at') is not None and event['settle_at'] > account.time:
            account.unsettled.append((event['settle_at'], str(-amount)))

    @staticmethod
    @ledger_context()
    def balances(account):
        equity = sum(account.position(s) * p for s, p in account.marks.items())
        locked = sum(D(amount) for _, amount in account.unsettled)
        return account.cash + equity + account.receivable, D(0), account.cash - locked

    @staticmethod
    @ledger_context()
    def activity(account, event):
        if event['kind'] != 'dividend':
            raise ValueError(event['kind'])
        account.cash += money(D(event['per_share']) * account.position(event['symbol']))
