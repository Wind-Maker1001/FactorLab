"""Independent lot allocation, cost, reservation and cash conservation oracle."""
import json
import random
import sys
import tempfile
from collections import defaultdict
from decimal import Decimal as D, ROUND_HALF_UP, ROUND_CEILING
from pathlib import Path

from fl2.amounts import ledger_context
from fl2.portfolio import Portfolio
from fl2policies import decide, rules


def cents(x):
    return D(x).quantize(D('.01'), rounding=ROUND_HALF_UP)


class Reference:
    def __init__(self, asset):
        self.future = asset == 'perp'
        self.lot = D('.001') if self.future else D(1)
        self.cash = self.synthetic = D(10000)
        self.fees = D(0)
        self.price = {}
        self.holdings = defaultdict(int)
        self.owners = defaultdict(dict)
        self.basis = defaultdict(D)
        self.open = {}
        self.seen = set()
        self.events = 0

    def apply(self, e, account):
        self.events += 1
        kind, symbol, oid = e['kind'], e.get('symbol'), e.get('oid')
        if kind == 'decision':
            for key, o in e['orders'].items():
                self.open[key] = (o['qty'], dict(o['owners']), D(o['limit']) * self.lot)
        elif kind == 'mark':
            self.price[symbol] = D(e['price']) * self.lot
        elif kind == 'terminal':
            del self.open[oid]
        elif kind == 'funding':
            self.cash -= D(e['amount'])
            self.synthetic -= D(e['amount'])
        elif kind == 'fill':
            assert e['fid'] not in self.seen
            self.seen.add(e['fid'])
            q, px = e['qty'], D(e['price']) * self.lot
            fee = cents(abs(q) * px / 2000)
            remaining, weights, limit = self.open[oid]
            assert abs(q) <= abs(remaining) and (px - limit) * q <= 0
            quota = {k: D(abs(q) * n) / abs(remaining) for k, n in weights.items()}
            by_fraction = sorted(quota, key=lambda k: (int(quota[k]) - quota[k], k))
            extra = abs(q) - sum(map(int, quota.values()))
            for i, k in enumerate(by_fraction):
                amount = int(quota[k]) + (i < extra)
                if amount:
                    weights[k] -= amount
                    account_owners = self.owners[symbol]
                    account_owners[k] = account_owners.get(k, 0) + (amount if q > 0 else -amount)
            if q == remaining:
                del self.open[oid]
            else:
                self.open[oid] = (remaining - q, weights, limit)
            self.fees += fee
            self.cash -= fee
            self.synthetic -= fee + q * px
            if self.future:
                if q > 0:
                    self.basis[symbol] += q * px
                else:
                    cost = cents(-q * self.basis[symbol] / self.holdings[symbol])
                    self.cash -= q * px + cost
                    self.basis[symbol] -= cost
            else:
                self.cash -= q * px
            self.holdings[symbol] += q
        reserved = D(0)
        for q, weights, unit in self.open.values():
            assert sum(weights.values()) == abs(q)
            reserve = (unit / 2000).quantize(D('.01'), rounding=ROUND_CEILING)
            if q > 0:
                reserve += (unit / (3 if self.future else 1)).quantize(D('.01'), rounding=ROUND_CEILING)
            reserved += reserve * abs(q)
        notional = sum((self.price[s] * n for s, n in self.holdings.items()), D(0))
        margin = cents(notional / 3) if self.future else 0
        nav = self.synthetic + notional
        snapshot = account.snapshot()
        assert self.owners == snapshot['positions'], (e, self.owners, snapshot)
        expected = dict(cash=self.cash, fees=self.fees, nav=nav, margin=margin, reserved=reserved,
                        available=(nav if self.future else self.cash) - margin - reserved)
        for key, amount in expected.items():
            assert D(snapshot[key]) == amount, (e, key, amount, snapshot)


class Checked(Portfolio):
    def __init__(self, root, asset):
        self.oracle = Reference(asset)
        super().__init__(root, asset)

    def apply(self, e):
        super().apply(e)
        self.oracle.apply(e, self.account)


def run(root, asset, seed):
    rng = random.Random(seed)
    p = Checked(root, asset)
    state = {}
    with p:
        for now in range(60, 12001, 60):
            ticks, targets = {}, {}
            for s in 'ABC':
                price = rng.randint(96, 104) * (1000 if asset == 'perp' else 1)
                ticks[s] = dict(price=price, tradable=rng.random() > .05, volume=rng.randrange(1, 18),
                                funding='.001' if now % 600 == 0 else '0')
                forecast = dict(asset=asset, unit='pct^2', horizon='1-session', model='garch11', observed_at=now-1, published_at=now,
                                expires_at=now+60, variance=rng.choice([1, 3, 5, 9, 15]))
                with ledger_context():
                    weights, state[s] = decide(asset, now, forecast, state.get(s, {}), rules('garch11'))
                targets[s] = {f'{k}-{s}': int(32 * D(str(t['weight']))) for k, t in weights.items()}
            p.minute(now, ticks, targets)
            if now % 240 == 0 and p.account.pending:
                p.cancel(rng.choice(list(p.account.pending)), now)
            for s in ticks:
                assert p.account.position(s) == p.venue.position(s)
        return dict(events=p.oracle.events, fills=len(p.oracle.seen), seed=seed, final=p.account.snapshot())


if __name__ == '__main__':
    results = []
    for seed in (17, 29):
        with tempfile.TemporaryDirectory() as root:
            for asset in ('stock', 'perp'):
                results.append(dict(asset=asset, **run(root, asset, seed)))
    Path(sys.argv[1]).write_text(json.dumps(results, indent=2))
    print(sum(r['events'] for r in results), 'events;', sum(r['fills'] for r in results), 'unique fills')
