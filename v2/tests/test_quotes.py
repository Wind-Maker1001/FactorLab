from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from fl2.execution import Book, execute
from fl2.portfolio import Portfolio
from fl2.venues import EXACT_MATCH_VERSION, match, Venue


def tick(**changes):
    return dict(dict(price='100', volume=10, tradable=True), **changes)


def policy(asset, now, forecast, state, config):
    return ({'one': dict(weight='.08', expires_at=120)} if now == 60 else {}), state


class Quotes(TestCase):
    def test_decimal_boundaries(self):
        from decimal import Decimal, ROUND_DOWN, localcontext
        from fl2.amounts import money, settle
        from fl2.ledger import Account, Pool

        with localcontext(prec=5, rounding=ROUND_DOWN):
            self.assertEqual(money(Decimal('1234.561')), Decimal('1234.56'))
            basis, _ = settle(9, Decimal('1000.71'), -1, Decimal('111.13'))
            self.assertEqual(basis, Decimal('889.52'))
            self.assertEqual(Pool('stock', 10000).reservation(dict(qty=9, reserve='111.19')), Decimal('1000.71'))
            account = Account('stock')
            account.mark('100.01', 60)
            account.order('a', 1, '100.01')
            account.fill('a', 'fid', 1, '100.01', '0.05')
            self.assertEqual(account.cash, Decimal('9899.94'))

    def test_match_resume_context(self):
        from decimal import getcontext, localcontext, ROUND_DOWN

        orders = {owner: dict(qty=1, limit='110') for owner in 'AB'}
        fills = match(orders, tick(price='105.00', time=60, volume=2))
        for owner, precision in [('A', 5), ('B', 4)]:
            with localcontext(prec=precision, rounding=ROUND_DOWN) as outer:
                fill = next(fills)
                self.assertIs(getcontext(), outer)
                self.assertEqual((fill['oid'], fill['price'], fill['fee']), (owner, '105.11', '0.05'))
        fills.close()

    def test_controlled_exchange_context(self):
        from decimal import Decimal, ROUND_DOWN, localcontext
        from fl2.host import Host

        def decide(asset, now, forecast, state, config):
            return {'A': dict(symbol='X', quantity=1, expires_at=now+60)}, state

        for control in ('stop', 'halt'):
            with TemporaryDirectory() as tmp, Host(Path(tmp), 'perp', {'A': (1, decide)}) as h:
                p = h.portfolio
                quotes = {'X': tick(price='100000')}
                self.assertTrue(h.tick(60, quotes))
                getattr(p, control)(61)
                with localcontext(prec=5, rounding=ROUND_DOWN):
                    p.venue.trade(120, quotes)
                    self.assertTrue(p.reconcile(120))
                    self.assertEqual(p.account.cash, Decimal('9999.95'))
                    self.assertEqual(p.account.control, 'STOPPED' if control == 'stop' else 'HALTED')
                    self.assertFalse(p.resume(120))

    def test_slippage_half_cent(self):
        prices = ['100004.'+'9'*23, '100005', '100005.'+'0'*22+'1']
        for side, below, rounded in [(1,'100105.00','100105.01'), (-1,'99904.99','99905.00')]:
            for raw, expected in zip(prices, (below,rounded,rounded)):
                quote = tick(time=60, price=raw)
                order = dict(qty=side,limit=expected,reduce_only=False)
                self.assertEqual(list(match({'x':order},quote,version=EXACT_MATCH_VERSION))[0]['price'],expected)
                limit = below if side > 0 else rounded
                fills = list(match({'x':dict(order,limit=limit)},quote,version=EXACT_MATCH_VERSION))
                self.assertEqual(bool(fills),expected==limit)

    def test_match_replay(self):
        order = {'x': dict(qty=4, limit='100105.00')}
        q = tick(time=60, price='100004.'+'9'*23, volume=2)
        self.assertEqual(list(match(order, q)), [])
        self.assertEqual(list(match(order, q, version='offline-slippage-v0')), [])
        with self.assertRaisesRegex(ValueError, 'version'):
            list(match(order, q, version='unknown'))
        for version in ('offline-slippage-v0', 'offline-exact-slippage-v1'):
            def fills(**changes):
                return list(match(order, dict(q, **changes), version=version))
            self.assertEqual(fills(tradable=False), [])
            first, = fills(price='100000')
            order['x']['qty'] -= first['qty']
            last, = fills(time=120, price='100000', volume=5)
            self.assertEqual((first['qty'],last['qty'],last['fee']), (2,2,'100.10'))
            order['x']['qty'] = 4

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
