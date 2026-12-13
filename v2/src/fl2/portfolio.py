"""One cash or cross-margin pool. Targets are long integer lots per strategy instance."""
from decimal import Decimal as D
from pathlib import Path

from .alpaca import Alpaca
from .exchange import Exchange
from .execution import Journal
from .ledger import Pool


class Portfolio(Journal):
    def __init__(self, directory, asset, cash=10000):
        root = Path(directory)
        super().__init__(root / f'{asset}-pool.sqlite', Pool(asset, cash))
        self.venue = Exchange(root / f'{asset}-market.sqlite', self.account.market)
        self.callback(self.venue.db.close)
        if not self.db.execute('SELECT 1 FROM events LIMIT 1').fetchone():
            self.append(dict(kind='opening', cash=str(cash)))

    def reconcile(self, now):
        if not self.venue.online:
            return False
        self.receive(self.venue, now)
        return True

    def resume(self, now):
        return self.venue.online and self.restart(self.venue, now)

    def cancel(self, oid, now):
        if self.venue.online:
            self.venue.cancel(oid, now)
            self.reconcile(now)

    def minute(self, now, ticks, targets, *, tif='GTC', end=None, send_before=None, states=None):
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
        event = dict(kind='decision', time=now, orders=orders)
        clipped = {symbol: {owner: q for owner, q in lots.items() if q < 0}
                   for symbol, lots in targets.items() if any(q < 0 for q in lots.values())}
        if clipped:
            event['long_only_clipped_to_zero'] = clipped
        if states:
            event['states'] = states
        self.append(event)
        if orders:
            self.resume(now)
        return True
