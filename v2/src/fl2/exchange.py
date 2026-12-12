"""Persistent offline matching clock. A quote applies to previously accepted orders only."""
import json
import sqlite3
from decimal import Decimal as D

from .amounts import RATE, money


class Exchange:
    online = True

    def __init__(self, path, protocol):
        self.db = sqlite3.connect(path)
        self.db.executescript('''
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS reports(seq INTEGER PRIMARY KEY, body TEXT);
            CREATE TABLE IF NOT EXISTS positions(symbol TEXT PRIMARY KEY, lots INTEGER);
            CREATE TABLE IF NOT EXISTS clock(time INTEGER);
            INSERT INTO clock SELECT -1 WHERE NOT EXISTS (SELECT 1 FROM clock);
        ''')
        self.protocol = protocol(self.db)
        self.arrival_quotes = {}

    records_receipt = True

    def absent(self, oid, order):
        # Complete synchronous order tables exclude any deferred acceptance.
        return self.protocol.lookup(oid, order) is None

    def facts(self, after):
        rows = self.db.execute('SELECT seq,body FROM reports WHERE seq>? ORDER BY seq', (after,))
        for seq, raw in rows:
            yield dict(json.loads(raw), seq=seq)

    def report(self, **event):
        self.db.execute('INSERT INTO reports(body) VALUES(?)', (json.dumps(event),))

    def send(self, oid, order, now):
        with self.db:
            remote = self.protocol.submit(oid, order, now)
            self.report(kind='accept', oid=oid, remote=remote, accepted_at=now)
            if order['tif'] == 'IOC':
                # A closed bar is not executable at submission. Only a fresh quote
                # timestamped at arrival supplies liquidity; never wait for another bar.
                symbol = order['symbol']
                quote = self.arrival_quotes.pop((now, symbol), None)
                o = order.copy()
                if quote:
                    self.match(oid, remote, o, now, quote, int(quote['volume']))
                if o['qty']:
                    self.terminal(oid, remote, o, now, 'expired')

    def terminal(self, oid, remote, o, now, reason):
        self.protocol.update(remote, o, reason)
        self.report(kind='terminal', oid=oid, cumulative=o['filled'], ended_at=now, reason=reason)

    def cancel(self, oid, now):
        with self.db:
            for client, remote, o in self.protocol.live():
                if client == oid:
                    end = o['end']
                    if end is not None and now >= end:
                        self.terminal(oid, remote, o, end, 'expired')
                    else:
                        self.terminal(oid, remote, o, now, 'canceled')
                    return

    def position(self, symbol):
        row = self.db.execute('SELECT lots FROM positions WHERE symbol=?', (symbol,)).fetchone()
        return row[0] if row else 0

    def fill(self, oid, remote, symbol, qty, price, now, settle_at=None):
        fid = self.protocol.execution(remote, symbol, qty, price, now)
        self.db.execute('INSERT INTO positions VALUES(?,?) ON CONFLICT(symbol) DO UPDATE SET lots=lots+excluded.lots',
                        (symbol, qty))
        self.report(kind='fill', oid=oid, fid=fid, symbol=symbol, qty=qty, price=str(price),
                    fee=str(money(abs(qty) * self.protocol.unit * price * RATE)),
                    executed_at=now, settle_at=settle_at)

    def trade(self, now, ticks):
        if now <= self.db.execute('SELECT time FROM clock').fetchone()[0]:
            return
        self.arrival_quotes = {(now, s): t['arrival'] for s, t in ticks.items() if 'arrival' in t and t['tradable']}
        volume = {}
        with self.db:
            self.db.execute('UPDATE clock SET time=?', (now,))
            for symbol, tick in ticks.items():
                volume[symbol] = int(tick['volume']) if tick['tradable'] else 0
                mark = D(str(tick.get('mark', tick['price'])))
                self.report(kind='mark', symbol=symbol, price=str(mark), time=now)
                if tick.get('funding') and self.protocol.leverage > 1:
                    charge = money(self.position(symbol) * self.protocol.unit * mark * D(str(tick['funding'])))
                    if charge:
                        self.report(kind='funding', symbol=symbol, amount=str(charge), time=now)
                if tick.get('dividend'):
                    self.report(kind='dividend', symbol=symbol, per_share=str(tick['dividend']), time=now)
            for oid, remote, o in list(self.protocol.live()):
                symbol = o['symbol']
                if o['end'] is not None and now >= o['end']:
                    self.terminal(oid, remote, o, o['end'], 'expired')
                    continue
                if symbol not in ticks:
                    continue
                tick = ticks[symbol]
                volume[symbol] -= self.match(oid, remote, o, now, tick, volume[symbol])
            for symbol, tick in ticks.items():
                if tick.get('adl') and self.protocol.leverage > 1:
                    for oid, remote, o in list(self.protocol.live()):
                        if o['symbol'] == symbol:
                            self.terminal(oid, remote, o, now, 'expired')
                    n = min(self.position(symbol), tick['adl'])
                    if n:
                        self.fill(None, 0, symbol, -n, D(str(tick['price'])), now)

    def match(self, oid, remote, o, now, tick, volume):
        symbol = o['symbol']
        matched = 0
        sign = 1 if o['qty'] > 0 else -1
        price = D(str(tick['price'])).quantize(self.protocol.tick)
        n = min(abs(o['qty']), volume)
        if sign < 0:
            n = min(n, self.position(symbol))
        if n and sign * (price - D(o['limit'])) <= 0:
            self.fill(oid, remote, symbol, sign * n, price, now, tick.get('settle_at'))
            matched = n
            o['filled'] += n
            o['qty'] -= sign * n
            self.protocol.update(remote, o)
        return matched
