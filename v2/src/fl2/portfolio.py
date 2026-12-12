"""One cash or cross-margin pool. Targets are long integer lots per strategy instance."""
import json
from decimal import Decimal as D, ROUND_CEILING
from pathlib import Path

from .alpaca import Alpaca
from .exchange import Exchange
from .execution import Journal
from .ledger import RATE, split
from .usdm import Futures


class Pool:
    def __init__(self, asset, cash):
        self.asset = asset
        self.cash = D(cash)
        self.fees = self.funding = self.realized = D(0)
        self.positions = {}
        self.marks = {}
        self.cost = {}
        self.pending = {}
        self.unsettled = []
        self.remote_cursor = self.count = 0
        self.time = self.decision_time = -1

    @property
    def market(self):
        return {'stock': Alpaca, 'perp': Futures}[self.asset]

    def position(self, symbol):
        return sum(self.positions.get(symbol, {}).values())

    @property
    def reserved(self):
        return sum((abs(o['qty']) * D(o['reserve']) for o in self.pending.values()), D(0))

    @property
    def available(self):
        return self.market.balances(self)[2] - self.reserved

    def snapshot(self):
        nav, margin, usable = self.market.balances(self)
        reserved = self.reserved
        return dict(cash=str(self.cash), nav=str(nav), margin=str(margin), reserved=str(reserved),
                    available=str(usable - reserved), fees=str(self.fees), funding=str(self.funding),
                    realized=str(self.realized), orders=self.count,
                    positions={k: v.copy() for k, v in self.positions.items()})

    def post(self, event):
        symbol, qty = event['symbol'], event['qty']
        owners = self.positions.setdefault(symbol, {})
        oid = event['oid']
        order = self.pending.get(oid)
        allocation = split(qty, order['owners'] if oid is not None else owners)
        self.market.post(self, symbol, qty, D(event['price']), event)
        for key, amount in allocation.items():
            owners[key] = owners.get(key, 0) + amount
            if order:
                order['owners'][key] -= abs(amount)
        if order:
            order['filled'] += abs(qty)
            order['qty'] -= qty
            if not order['qty'] or order.get('terminal') == order['filled']:
                del self.pending[oid]
        self.cash -= D(event['fee'])
        self.fees += D(event['fee'])

    def plan(self, symbol, targets, available, tif, end, send_before):
        orders = [o for o in self.pending.values() if o['symbol'] == symbol]
        if any(o['status'] != 'LIVE' for o in orders):
            return None
        held = self.positions.get(symbol, {})
        delta = {k: max(0, q) - held.get(k, 0) - sum((1 if o['qty'] > 0 else -1) * o['owners'].get(k, 0)
                                                    for o in orders) for k, q in targets.items()}
        sign = -1 if any(v < 0 for v in delta.values()) else 1
        if any(sign * o['qty'] < 0 for o in orders):
            return None
        demand = {k: abs(v) for k, v in delta.items() if v * sign > 0}
        price = self.marks[symbol].quantize(self.market.tick)
        notional = self.market.unit * price
        fee = (notional * RATE).quantize(D('.01'), rounding=ROUND_CEILING)
        reserve = fee
        qty = sum(demand.values())
        if sign > 0:
            reserve += (notional / self.market.leverage).quantize(D('.01'), rounding=ROUND_CEILING)
            qty = min(qty, int(available / reserve))
            if qty * notional < self.market.minimum:
                return None
        if qty <= 0:
            return None
        return dict(symbol=symbol, owners=split(qty, demand), qty=sign * qty, filled=0, limit=str(price),
                    reserve=str(reserve), reduce_only=sign < 0 and self.market.leverage > 1,
                    send_before=send_before, tif=tif, end=end, status='READY')


class Portfolio(Journal):
    def __init__(self, directory, asset, cash=10000):
        root = Path(directory)
        super().__init__(root / f'{asset}-pool.sqlite', Pool(asset, cash))
        self.venue = Exchange(root / f'{asset}-market.sqlite', self.account.market)
        self.callback(self.venue.db.close)
        if not self.db.execute('SELECT 1 FROM events LIMIT 1').fetchone():
            self.append(dict(kind='opening', cash=str(cash)))

    def dump(self):
        return json.dumps(vars(self.account), default=str)

    def restore(self, raw):
        data = json.loads(raw)
        for name in ('cash', 'fees', 'funding', 'realized'):
            data[name] = D(data[name])
        for name in ('cost', 'marks'):
            data[name] = {k: D(v) for k, v in data[name].items()}
        vars(self.account).update(data)

    def apply(self, e):
        a = self.account
        if 'seq' in e:
            a.remote_cursor = e['seq']
        kind = e['kind']
        oid = e.get('oid')
        if kind == 'opening':
            a.cash = D(e['cash'])
        elif kind == 'mark':
            a.time = e['time']
            a.marks[e['symbol']] = D(e['price'])
            a.unsettled = [v for v in a.unsettled if v[0] > a.time]
        elif kind == 'decision':
            a.decision_time = e['time']
            for key, order in e['orders'].items():
                a.pending[key] = order
        elif kind == 'sending':
            a.pending[oid]['status'] = 'UNKNOWN'
        elif kind == 'accept':
            if oid in a.pending:
                order = a.pending[oid]
                if 'accepted_at' not in order:
                    a.count += 1
                order.update(remote=e['remote'], accepted_at=e['accepted_at'])
                if 'terminal' not in order:
                    order['status'] = 'LIVE'
        elif kind == 'terminal':
            if oid in a.pending:
                order = a.pending[oid]
                if order['filled'] >= e['cumulative']:
                    del a.pending[oid]
                else:
                    order.update(terminal=e['cumulative'], status='AWAITING_FILLS')
        elif kind == 'fill':
            a.post(e)
        elif kind != 'duplicate':
            a.market.activity(a, e)

    def reconcile(self, now):
        if not self.venue.online:
            return False
        rows = self.venue.db.execute('SELECT seq,body FROM reports WHERE seq>? ORDER BY seq',
                                     (self.account.remote_cursor,))
        while page := rows.fetchmany(256):
            batch = []
            seen = set()
            for seq, raw in page:
                e = json.loads(raw)
                if e['kind'] == 'fill':
                    fid = e['fid']
                    if fid in seen or self.db.execute("SELECT 1 FROM events WHERE json_extract(body,'$.kind')='fill' "
                                                     "AND json_extract(body,'$.fid')=?", (fid,)).fetchone():
                        e = dict(kind='duplicate')
                    seen.add(fid)
                batch.append(dict(e, seq=seq, received_at=now))
            self.append_many(batch)
        return True

    def resume(self, now):
        if not self.reconcile(now):
            return False
        # This synchronous exchange has no deferred ingress. Once reopened under the
        # account lock, its complete order table can disprove an interrupted submit.
        for oid, order in list(self.account.pending.items()):
            if order['status'] == 'UNKNOWN':
                protocol = self.venue.protocol
                row = (protocol.query(oid) if isinstance(protocol, Alpaca)
                       else protocol.query(order['symbol'], oid))
                if row is None:
                    self.append(dict(kind='terminal', oid=oid, cumulative=0,
                                     reason='confirmed_absent', ended_at=now))
        ready = [(oid, o) for oid, o in self.account.pending.items() if o['status'] == 'READY']
        for oid, o in ready:
            if now >= o['send_before'] or (o['end'] is not None and now >= o['end']):
                self.append(dict(kind='terminal', oid=oid, cumulative=0, reason='unsent', ended_at=now))
                continue
            self.append(dict(kind='sending', oid=oid))
            self.venue.send(oid, o, now)
        if ready:
            self.reconcile(now)
        return True

    def cancel(self, oid, now):
        if self.venue.online:
            self.venue.cancel(oid, now)
            self.reconcile(now)

    def minute(self, now, ticks, targets, *, tif='GTC', end=None, send_before=None):
        if tif not in ('DAY', 'IOC', 'GTC') or tif == 'DAY' and (end is None or self.account.market != Alpaca):
            raise ValueError('DAY requires an equity session close')
        if now <= self.account.decision_time:
            return self.resume(now)
        ticks = {s: t for s, t in ticks.items() if D(str(t['price'])) > 0 and D(str(t.get('mark', 1))) > 0}
        self.venue.trade(now, ticks)
        if not self.resume(now):
            return False
        deadline = now + 60 if send_before is None else send_before
        orders = {}
        if now < deadline and (end is None or now < end):
            available = self.account.available
            for symbol in sorted(targets):
                if symbol not in ticks or not ticks[symbol]['tradable']:
                    continue
                order = self.account.plan(symbol, targets[symbol], available, tif, end, deadline)
                if order:
                    oid = f'{symbol}-{now}'
                    orders[oid] = order
                    available -= abs(order['qty']) * D(order['reserve'])
        self.append(dict(kind='decision', time=now, orders=orders))
        if orders:
            self.resume(now)
        return True
