"""Offline Alpaca Paper and USD-M fixtures: independent durable exchange logs."""
import json
import sqlite3
from decimal import Decimal as D, getcontext, localcontext

from .quotes import quote
from .amounts import RATE, ledger_context, money, settle


LEGACY_MATCH_VERSION = 'offline-slippage-v0'
EXACT_MATCH_VERSION = 'offline-exact-slippage-v1'


def match(open_orders, tick, *, version=LEGACY_MATCH_VERSION):
    """Replay unversioned orders with the original decimal-context pricing."""
    if version not in (LEGACY_MATCH_VERSION, EXACT_MATCH_VERSION):
        raise ValueError('unknown match version')
    with ledger_context():
        fills = _match(open_orders, tick, quote(tick), version)
    while True:
        with ledger_context():
            fill = next(fills, None)
        if fill is None:
            return
        yield fill


_BUY = D('1.001')
_SELL = D('0.999')


def _slipped(price, sign):
    factor = _BUY if sign > 0 else _SELL
    # Keep all product digits until money rounds the half-cent boundary.
    precision = max(len(price.as_tuple().digits) + 4, price.adjusted() + 5)
    if precision <= getcontext().prec:
        return money(price * factor)
    with localcontext(prec=precision):
        return money(price * factor)


def _match(open_orders, tick, volume, version=LEGACY_MATCH_VERSION):
    for oid, order in open_orders.items():
        sign = 1 if order['qty'] > 0 else -1
        raw = D(str(tick['price']))
        price = (_slipped(raw, sign) if version == EXACT_MATCH_VERSION
                 else money(raw * (1 + sign * D('0.001'))))
        if (price - D(order['limit'])) * sign > 0:
            continue
        qty = min(abs(order['qty']), volume)
        if not qty:
            break
        volume -= qty
        yield dict(kind='fill', oid=oid, fid=f"{oid}:{tick['time']}", qty=sign * qty,
                   price=str(price), fee=str(money(qty * price * RATE)))


class Venue:
    def __init__(self, path, asset):
        self.asset = asset
        self.db = sqlite3.connect(path)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY, body TEXT);
            CREATE TABLE IF NOT EXISTS facts(seq INTEGER PRIMARY KEY, body TEXT);
            CREATE TABLE IF NOT EXISTS balance(id INTEGER PRIMARY KEY, position INTEGER, cash TEXT, basis TEXT);
            INSERT OR IGNORE INTO balance VALUES(1,0,'10000','0');
            CREATE TABLE IF NOT EXISTS clock(time INTEGER);
            INSERT INTO clock SELECT -1 WHERE NOT EXISTS(SELECT 1 FROM clock);
        """)
        if asset == 'perp':
            self.db.execute('''CREATE TABLE IF NOT EXISTS funding_receipts(
                time INTEGER PRIMARY KEY, position INTEGER, price TEXT, rate TEXT,
                charge TEXT, cash_before TEXT, cash_after TEXT)''')
        self.online = True

    def _fact(self, event):
        self.db.execute('INSERT INTO facts(body) VALUES(?)', (json.dumps(event),))

    def send(self, oid, order, now=None):
        with self.db:
            self.db.execute('INSERT INTO orders VALUES(?,?)', (oid, json.dumps(order)))
            self._fact(dict(kind='accept', oid=oid))

    def cancel(self, oid):
        with self.db:
            self.db.execute('UPDATE orders SET body=NULL WHERE id=?', (oid,))
            self._fact(dict(kind='cancel', oid=oid))

    @ledger_context()
    def trade(self, tick):
        if self.db.execute('SELECT time FROM clock').fetchone()[0] >= tick['time']:
            return
        volume = quote(tick)
        orders = {k: json.loads(v) for k, v in self.db.execute(
            'SELECT id,body FROM orders WHERE body IS NOT NULL ORDER BY rowid')}
        position, value, cost = self.db.execute('SELECT position,cash,basis FROM balance').fetchone()
        basis = D(cost)
        cash = D(value)
        with self.db:
            self.db.execute('UPDATE clock SET time=?', (tick['time'],))
            if self.asset == 'perp':
                rate = D(str(tick.get('funding', 0)))
                price = D(str(tick['price']))
                charge = money(position * price * rate)
                cash -= charge
                if position and rate:
                    # Funding precedes all fills at this mark and does not advance the order cursor.
                    self.db.execute('INSERT INTO funding_receipts VALUES(?,?,?,?,?,?,?)',
                                    (tick['time'], position, str(price), str(rate), str(charge), value, str(cash)))
            for event in _match(orders, tick, volume):
                oid, qty = event['oid'], event['qty']
                order = orders[oid]
                if order['reduce_only'] and not 0 <= position + qty < position:
                    raise ValueError('venue reduce-only violation')
                if self.asset == 'perp':
                    basis, realized = settle(position, basis, qty, D(event['price']))
                    cash += realized
                position += qty
                cash -= D(event['fee'])
                if self.asset == 'stock':
                    cash -= qty * D(event['price'])
                order['qty'] -= qty
                self.db.execute('UPDATE orders SET body=? WHERE id=?',
                                (json.dumps(order) if order['qty'] else None, oid))
                self._fact(event)
            self.db.execute('UPDATE balance SET position=?,cash=?,basis=?', (position, str(cash), str(basis)))

    records_receipt = False

    def absent(self, oid, order):
        # The old asynchronous fixture permits a later acceptance after a missing query.
        return False

    def facts(self, after):
        if not self.online:
            raise ConnectionError(self.asset)
        for seq, raw in self.db.execute('SELECT seq,body FROM facts WHERE seq>? ORDER BY seq', (after,)):
            yield dict(json.loads(raw), seq=seq)
