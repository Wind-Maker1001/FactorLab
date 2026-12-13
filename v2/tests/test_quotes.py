from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from fl2.execution import Book, execute
from fl2.portfolio import Portfolio
from fl2.venues import Venue


def tick(**changes):
    return dict(dict(price='100', volume=10, tradable=True), **changes)


def policy(asset, now, forecast, state, config):
    return ({'one': dict(weight='.08', expires_at=120)} if now == 60 else {}), state


class Quotes(TestCase):
    def test_single(self):
        with TemporaryDirectory() as directory:
            path = Path(directory)
            venue = Venue(path/'venue', 'stock')
            with closing(venue.db), Book(path/'book', 'stock') as book:
                def step(now, **changes):
                    return list(execute(book, venue, [(tick(time=now, **changes), None)], {}, policy))
                step(60)
                before = book.account.snapshot()
                for key, values in [('price', [0, -100, '.001', 'NaN']), ('tradable', ['false', 1]),
                                    ('volume', [-1, True, '.1', 'Infinity'])]:
                    for value in values:
                        with self.assertRaisesRegex(ValueError, key):
                            step(120, **{key: value})
                        self.assertEqual(book.account.snapshot(), before)
                        self.assertEqual(venue.db.execute('SELECT time FROM clock').fetchone(), (60,))
                self.assertEqual(step(120, volume='1')[0]['position'], '1')
                self.assertFalse(step(120))
                self.assertEqual(step(180)[0]['cash'], '9198.80')

    def test_atomic_batch(self):
        for volume in (0, 1, 10):
            with TemporaryDirectory() as directory:
                with Portfolio(directory, 'stock') as p:
                    p.minute(60, {'A': tick()}, {'A': {'one': 8}})
                    p.checkpoint()
                    previous = p.dump()
                    for fields in (dict(volume=-1), dict(price=-100), dict(mark=0), dict(tradable='false'),
                                   dict(arrival={'price': 100, 'volume': True}), dict(volume=1.5)):
                        with self.assertRaisesRegex(ValueError, 'B at 120'):
                            p.minute(120, {'A': tick(), 'B': tick(**fields)}, {})
                        self.assertEqual(p.dump(), previous)
                        self.assertEqual(p.venue.position('A'), 0)
                with Portfolio(directory, 'stock') as p:
                    self.assertEqual(p.dump(), previous)
                    p.minute(120, {'A': tick(volume=volume)}, {})
                    p.minute(120, {'A': tick()}, {})
                    n = min(volume, 8)
                    self.assertEqual(p.account.position('A'), n)
                    self.assertEqual(p.venue.position('A'), n)
                    self.assertEqual(p.account.fees*100, 5*n)
                    self.assertEqual(sum(o['qty'] for o in p.account.pending.values()), 8-n)
                    self.assertEqual(p.account.reserved*100, 10005*(8-n))
                    p.minute(180, {'A': tick()}, {})
                    self.assertEqual(p.account.position('A'), 8)

    def test_bad_receipt(self):
        with TemporaryDirectory() as directory:
            with Portfolio(directory, 'stock') as p:
                p.minute(60, {'A': tick()}, {'A': {'one': 8}})
                before = p.dump()
                with p.venue.db:
                    p.venue.report(kind='fill', oid='A-60', fid='bad', symbol='A', qty=-1, price='100', fee='.05')
                with self.assertRaisesRegex(ValueError, 'quantity'):
                    p.reconcile(120)
                self.assertEqual(p.dump(), before)
            with Portfolio(directory, 'stock') as p:
                self.assertEqual(p.dump(), before)
                self.assertEqual(next(p.venue.facts(p.account.remote_cursor))['fid'], 'bad')
                with self.assertRaisesRegex(ValueError, 'quantity'):
                    p.resume(180)

    def test_boolean_targets(self):
        with TemporaryDirectory() as directory:
            with Portfolio(directory, 'stock') as p:
                with self.assertRaisesRegex(ValueError, 'quantity'):
                    p.minute(60, {'A': tick()}, {'A': {'one': True}})
                self.assertFalse(p.account.pending)
                p.minute(60, {'A': tick()}, {'A': {'one': 3}})
                with self.assertRaisesRegex(ValueError, 'quantity'):
                    p.minute(120, {'A': tick(volume=2)}, {'A': {'one': False}})
                self.assertEqual(p.account.position('A'), 2)
                with self.assertRaisesRegex(ValueError, 'quantity'):
                    p.account.plan('A', {'one': False}, p.account.available, 'GTC', None, 180)
            with Portfolio(directory, 'stock') as p:
                p.minute(120, {'A': tick()}, {'A': {'one': 5}})
                self.assertEqual(p.account.pending['A-120']['qty'], 2)
                p.minute(180, {'A': tick(volume=0)}, {'A': {'one': 5}})
                self.assertEqual(len(p.account.pending), 2)
                with self.assertRaisesRegex(ValueError, 'quantity'):
                    p.minute(240, {'A': tick()}, {'A': {'one': False}})
                self.assertEqual(p.account.position('A'), 5)
                self.assertFalse(p.account.pending)
                p.minute(240, {'A': tick()}, {'A': {'one': 0}})
                p.minute(300, {'A': tick()}, {})
                self.assertEqual(p.account.position('A'), 0)
