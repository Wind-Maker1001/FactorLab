import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch

from fl2.execution import Book, execute, recover, replay
from fl2.ledger import Account, plan, split
from fl2.simulation import compare, simulate
from fl2.strategy import decide, freeze, rules
from fl2.venues import Venue


def forecast(asset='stock', model='garch11'):
    return dict(asset=asset, model=model, observed_at=0, published_at=1, expires_at=601,
                variance=1 if model == 'garch11' else 4)


def tick(time, asset='stock', volume=2):
    return dict(asset=asset, time=time, volume=volume, price=100, tradable=time != 120,
                funding=0.001 if time == 240 and asset == 'perp' else 0)


class Finance(unittest.TestCase):
    def test_cash(self):
        a = Account('stock', 1000)
        a.order('o', 5, 100)
        self.assertEqual(a.reserved, 500)
        a.fill('o', 'f', 2, 99, 0)
        self.assertEqual((a.cash, a.reserved, a.available), (802, 300, 502))
        a.cancel('o')
        a.fill('o', 'f', 2, 99, 0)
        self.assertEqual(a.available, 802)

    def test_margin(self):
        a = Account('perp', 1000)
        a.mark(100, 1)
        a.order('o', 3, 100)
        a.fill('o', 'f', 3, 100, 0)
        a.mark(100, 2, '0.001')
        self.assertEqual((a.margin, a.cash, a.available), (100, D('999.70'), D('899.70')))
        with self.assertRaises(ValueError):
            a.order('r', -4, 99, reduce_only=True)
        a.mark(110, 3)
        self.assertEqual(a.nav, D('1029.70'))
        a.order('close', -3, 110, reduce_only=True)
        a.fill('close', 'exit', -3, 110, 0)
        self.assertEqual(a.cash, D('1029.70'))
        self.assertEqual(a.basis, 0)

    def test_budget_and_opposing_targets(self):
        a = Account('stock', 1000)
        a.mark(100, 1)
        targets = {k: dict(weight=1, expires_at=61) for k in ('risk', 'fixed')}
        order = plan(a, targets)
        self.assertEqual(order['owners'], {'fixed': 5, 'risk': 4})
        a.order(**order)
        self.assertIsNone(plan(a, targets))
        a.fill(order['oid'], 'p', 3, 100, '0.01')
        self.assertEqual(a.positions, {'fixed': 2, 'risk': 1})
        self.assertEqual(sum(a.flows.values()), D('-300.01'))
        a.cancel(order['oid'])
        targets['risk']['weight'] = 0
        self.assertEqual(plan(a, targets)['qty'], -1)
        self.assertEqual(split(1, {'a': 1, 'b': 1}), {'a': 1})

    def test_published_variance_on_either_side_of_lot_boundary(self):
        for asset, variance, qty in [('stock', 39.682539682539684, 9), ('stock', 39.68253968253968, 10),
                                     ('perp', 76.10350076103501, 5), ('perp', 76.103500761035, 6)]:
            account = Account(asset)
            account.mark(100, 1)
            data = dict(forecast(asset), variance=variance)
            targets, _ = decide(asset, 1, data, {}, rules('garch11', False))
            self.assertEqual(plan(account, targets)['qty'], qty)

    def test_stale_and_schedule(self):
        p = rules('garch11')
        f = forecast()
        for t, value in [(0, f), (601, f), (60, None)]:
            self.assertEqual(decide('stock', t, value, {}, p), ({}, {}))
        targets, state = decide('stock', 1, f, {}, p)
        self.assertAlmostEqual(float(targets['risk']['weight']), 10 / 252**0.5)
        self.assertIn('fixed', targets)
        self.assertNotIn('fixed', decide('stock', 61, f, state, p)[0])
        self.assertIn('fixed', decide('stock', 300, f, state, p)[0])


class Recovery(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = self.root / 'stock.sqlite'
        self.venue = Venue(self.root / 'stock-venue.sqlite', 'stock')
        self.addCleanup(self.venue.db.close)
        self.intent = dict(kind='decision', state={}, targets={}, order=dict(
            oid='a', qty=5, limit='101', expires_at=120))

    def test_ready_and_expired(self):
        with Book(self.db, 'stock') as b:
            b.append(self.intent)
            with self.assertRaises(OSError):
                Book(self.db, 'stock')
        result = recover(self.root, now=120)['stock']
        self.assertEqual(result['orders'], 0)
        self.assertEqual(D(result['reserved']), 0)

    def test_unknown_and_independent_market(self):
        with Book(self.db, 'stock') as b:
            b.append(self.intent)
            with self.assertRaises(InterruptedError):
                b.resume(self.venue, 60, 'unknown')
        with Book(self.db, 'stock') as b:
            b.resume(self.venue, 121)
            self.assertEqual(b.account.snapshot()['risk'], 'UNKNOWN')
            self.assertEqual(b.account.reserved, 505)
            self.assertEqual(self.venue.db.execute('SELECT count(*) FROM orders').fetchone()[0], 0)
            self.venue.send('a', b.account.pending['a'])
            b.resume(self.venue, 122)
            self.assertEqual(b.account.count, 1)
        with Book(self.root / 'perp.sqlite', 'perp') as b:
            b.append(self.intent)
        facts = Venue.facts
        def offline(venue, after):
            if venue.asset == 'stock':
                raise ConnectionError()
            return facts(venue, after)
        with patch.object(Venue, 'facts', offline):
            result = recover(self.root, now=60)
        self.assertEqual(result['stock']['risk'], 'UNRECONCILED')
        self.assertEqual(result['perp']['orders'], 1)

    def test_partial_cancel_late_duplicate(self):
        with Book(self.db, 'stock') as b:
            b.append(self.intent)
            with self.assertRaises(InterruptedError):
                b.resume(self.venue, 60, 'accepted')
        with Book(self.db, 'stock') as b:
            b.resume(self.venue, 61)
            self.venue.trade(tick(180))
            b.reconcile(self.venue)
            self.assertEqual((b.account.position, b.account.reserved), (2, 303))
            b.checkpoint()
        self.venue.trade(tick(240, volume=1))
        self.venue.cancel('a')
        with Book(self.db, 'stock') as b:
            b.resume(self.venue, 300)
            self.assertEqual((b.account.position, b.account.reserved), (3, 0))
            expected = b.account.snapshot()
            with self.assertRaises(InterruptedError):
                b.checkpoint(interrupt=True)
        with self.venue.db:
            self.venue._fact(dict(kind='fill', oid='a', fid='a:180', qty=2, price='100.10', fee='0.10'))
        with Book(self.db, 'stock') as b:
            b.resume(self.venue, 360)
            self.assertEqual(b.account.snapshot(), expected)
            self.assertEqual(self.venue.db.execute('SELECT count(*) FROM orders').fetchone()[0], 1)

    def test_interrupted_mark(self):
        package = rules('garch11')
        events = [(tick(i), forecast()) for i in (60, 120, 180, 240)]
        with Book(self.db, 'stock') as b:
            list(execute(b, self.venue, events[:2], package))
            with patch.object(b, 'append_many', side_effect=InterruptedError):
                with self.assertRaises(InterruptedError):
                    list(execute(b, self.venue, events[2:], package))
        with Book(self.db, 'stock') as b:
            list(execute(b, self.venue, events, package))
            self.assertEqual(list(b.trace()), list(simulate(events, 'stock', package)))

    def test_pair(self):
        assets = ['stock', 'perp']
        fixtures = {'forecasts': [forecast(a, m) for a in assets for m in ['garch11', 'ewma']],
                    'minutes': [tick(i, a) for a in assets for i in range(60, 721, 60)]}
        for name, rows in fixtures.items():
            (self.root / f'{name}.json').write_text(json.dumps(rows))
        study = dict(sample='test', split='fixture', assets={
            a: dict(selected='garch11', selection_end=0) for a in assets})
        (self.root / 'study.json').write_text(json.dumps(study))
        for row in fixtures['forecasts']:
            row.update(sample='test', version=1, unit='pct^2', state=dict(
                observed_at=0, previous=1., residual=1., omega=.02, alpha=.08, beta=.90))
        (self.root / 'forecasts.json').write_text(json.dumps(fixtures['forecasts']))
        freeze(self.root)
        baseline = compare(self.root)
        actual = replay(self.root)
        self.assertEqual(replay(self.root), actual)
        def restart(asset):
            with Book(self.root / f'{asset}.sqlite', asset) as b:
                return b.account.snapshot()
        with ThreadPoolExecutor(2) as pool:
            snapshots = list(pool.map(restart, assets))
        for asset, snapshot in zip(assets, snapshots):
            self.assertEqual(baseline[asset + '-pair'], actual[asset])
            self.assertEqual(actual[asset]['decisions'], 9)
            for key, value in snapshot.items():
                self.assertEqual(actual[asset]['final'][key], value)
