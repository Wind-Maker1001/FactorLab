import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch

from fl2.execution import Book, recover
from fl2.ledger import Account, plan, split
from fl2.venues import Venue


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
        Venue(self.root / 'perp-venue.sqlite', 'perp').db.close()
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
