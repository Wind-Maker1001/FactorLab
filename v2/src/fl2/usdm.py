"""Linear USD-M, one-way long, cross margin; exchange IDs pair with symbol."""
import json
from decimal import Decimal as D

from .amounts import ledger_context, money, settle


class Futures:
    unit = D('.001')
    tick = D('.1')
    leverage = 3
    minimum = 5

    def __init__(self, db):
        self.db = db
        db.executescript('''
            CREATE TABLE IF NOT EXISTS futures(symbol TEXT, orderId INTEGER, client TEXT,
                status TEXT, body TEXT, PRIMARY KEY(symbol,orderId), UNIQUE(symbol,client));
            CREATE INDEX IF NOT EXISTS futures_open ON futures(status);
            CREATE TABLE IF NOT EXISTS trades(symbol TEXT, id INTEGER, orderId INTEGER,
                qty TEXT, price TEXT, time INTEGER, PRIMARY KEY(symbol,id));
        ''')

    @ledger_context()
    def submit(self, oid, o, now):
        if o['tif'] not in ('GTC', 'IOC') or D(o['limit']) % self.tick:
            raise ValueError('USD-M order terms')
        if not o['reduce_only'] and o['qty'] * self.unit * D(o['limit']) < self.minimum:
            raise ValueError('minimum notional')
        symbol = o['symbol']
        remote, = self.db.execute('SELECT coalesce(max(orderId),0)+1 FROM futures WHERE symbol=?',
                                  (symbol,)).fetchone()
        self.db.execute('INSERT INTO futures VALUES(?,?,?,?,?)', (symbol, remote, oid, 'NEW', json.dumps(o)))
        return remote

    def lookup(self, client, order):
        return self.query(order['symbol'], client)

    def query(self, symbol, client):
        row = self.db.execute('SELECT orderId,status,body FROM futures WHERE symbol=? AND client=?',
                              (symbol, client)).fetchone()
        if row:
            return dict(symbol=symbol, orderId=row[0], status=row[1],
                        executedQty=str(self.unit * json.loads(row[2])['filled']))

    def live(self):
        for oid, remote, raw in self.db.execute(
                "SELECT client,orderId,body FROM futures WHERE status IN ('NEW','PARTIALLY_FILLED') ORDER BY rowid"):
            yield oid, remote, json.loads(raw)

    def update(self, remote, o, reason=None):
        status = reason.upper() if reason else ('FILLED' if not o['qty'] else 'PARTIALLY_FILLED')
        self.db.execute('UPDATE futures SET status=?,body=? WHERE symbol=? AND orderId=?',
                        (status, json.dumps(o), o['symbol'], remote))

    def execution(self, remote, symbol, qty, price, now):
        key, = self.db.execute('SELECT coalesce(max(id),0)+1 FROM trades WHERE symbol=?', (symbol,)).fetchone()
        self.db.execute('INSERT INTO trades VALUES(?,?,?,?,?,?)',
                        (symbol, key, remote, str(self.unit * qty), str(price), now))
        return f'{symbol}:{key}'

    def history(self, symbol, from_id=1, limit=100):
        rows = self.db.execute('SELECT id,orderId,qty,price,time FROM trades WHERE symbol=? AND id>=? '
                               'ORDER BY id LIMIT ?', (symbol, from_id, limit))
        return [dict(id=i, orderId=o, qty=q, price=p, time=t) for i, o, q, p, t in rows]

    @classmethod
    @ledger_context()
    def post(cls, account, symbol, qty, price, event):
        account.cost[symbol], realized = settle(account.position(symbol), account.cost.get(symbol, D(0)),
                                               qty, cls.unit * price)
        account.cash += realized
        account.realized += realized

    @classmethod
    @ledger_context()
    def balances(cls, account):
        notional = sum((account.position(s) * p * cls.unit for s, p in account.marks.items()), D(0))
        equity = account.cash + notional - sum(account.cost.values())
        margin = money(notional / cls.leverage)
        return equity, margin, equity - margin

    @staticmethod
    @ledger_context()
    def activity(account, event):
        if event['kind'] != 'funding':
            raise ValueError(event['kind'])
        charge = D(event['amount'])
        account.cash -= charge
        account.funding += charge


class WholeContracts(Futures):
    """Early fixtures quote one coin per lot, not a milli-coin."""
    unit = D(1)
