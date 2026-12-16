import json
import shutil
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from fl2.decisions import strategy, read
from fl2.execution import Book, execute, prepare, replay
from fl2.simulation import instances, stream
from fl2.venues import Venue


def target(asset, now, forecast, state, config):
    value = strategy('position', asset, now + 60, quantity=3 if now == 60 else 5, unit='share')
    return {config['instance']: value}, {'last': now}


target.release = 'test/position/1'


class Decisions(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        ticks = [dict(asset='stock', time=t, volume=v, price=100, tradable=True)
                 for t, v in [(60, 2), (120, 2), (180, 0), (240, 3)]]
        (self.root / 'minutes.json').write_text(json.dumps(ticks))

    def test_book_decimal_context(self):
        from decimal import Inexact, ROUND_DOWN, getcontext, localcontext
        from fl2.simulation import simulate

        def decide(asset, now, forecast, state, config):
            return {'A': dict(weight='0.02', expires_at=now + 60)}, state

        events = [(dict(price='100.01', volume=5, time=t, tradable=True), None) for t in (60, 120)]
        for asset, cash in [('stock', '9899.84'), ('perp', '9999.95')]:
            expected = list(simulate(events, asset, {}, decide))
            self.assertEqual(expected[-1]['cash'], cash)
            for checkpoint in (False, True):
                path = self.root / f'{asset}-{checkpoint}.sqlite'
                with self.subTest(asset=asset, checkpoint=checkpoint), localcontext(prec=5, rounding=ROUND_DOWN) as ctx:
                    ctx.traps[Inexact] = True
                    with Book(path, asset) as book:
                        venue = Venue(path.with_suffix('.venue'), asset)
                        book.callback(venue.db.close)
                        for trace in (simulate(events, asset, {}, decide), execute(book, venue, events, {}, decide)):
                            for actual, reference in zip(trace, expected, strict=True):
                                self.assertIs(getcontext(), ctx)
                                self.assertEqual(actual, reference)
                        self.assertEqual(Decimal(venue.db.execute('SELECT cash FROM balance').fetchone()[0]), Decimal(cash))
                        if checkpoint:
                            book.checkpoint()
                    with Book(path, asset) as book:
                        self.assertEqual(list(book.trace()), expected)
                        self.assertEqual(book.account.available, Decimal(expected[-1]['available']))
                        self.assertEqual(book.account.cash, Decimal(cash))
                with Book(path, asset) as book:
                    self.assertEqual(book.account.cash, Decimal(cash))

    def bind(self, kind, callback):
        spec = dict(version=1, output=kind, output_version=1)
        package = dict(assets=dict(stock=dict(instances=dict(one=spec))))
        (self.root / 'rules.json').write_text(json.dumps(package))
        return instances({'one': (1, callback)}, self.fail)

    def test_quantity_resume(self):
        fn = self.bind('position', target)
        run, package = prepare(self.root, fn)
        self.addCleanup(shutil.rmtree, run)
        with Book(run/'stock.sqlite', 'stock') as book:
            venue = Venue(run/'stock-venue.sqlite', 'stock')
            book.callback(venue.db.close)
            rows = list(execute(book, venue, list(stream(self.root, 'stock', []))[:2], package['assets']['stock'], fn))
            self.assertEqual([r['order']['qty'] for r in rows], [3, 2])
            self.assertEqual(book.account.positions, {'one': 2})
            self.assertEqual(book.account.reserved, Decimal('300.78'))
            self.assertEqual(book.account.fees, Decimal('.10'))
            self.assertEqual([o['status'] for o in book.account.pending.values()], ['LIVE', 'LIVE'])
            book.checkpoint()
        replay(self.root, fn, resume=run)
        with Book(run/'stock.sqlite', 'stock') as book:
            rows = list(book.trace())
            self.assertEqual([r['order'] for r in rows[2:]], [None, None])
            self.assertEqual(book.account.positions, {'one': 5})
            self.assertEqual(book.account.reserved, 0)
            self.assertEqual(book.account.fees, Decimal('.25'))
            self.assertEqual(book.account.state['one']['state'], {'last': 240})
            self.assertEqual(read(rows[-1]['targets']['one'])['quantity'], 5)

    def test_decision_terms(self):
        bid = dict(side='buy', price=99, quantity=2, expires_at=350)
        ask = dict(side='sell', price=101, quantity=2, expires_at=340)
        leg = dict(asset='stock', side='buy', quantity=2, hedge_ratio=1, residual=1)
        examples = dict(weight=dict(weight=.04, benchmark='account', basis='nav'),
                        risk=dict(amount=.1, measure='volatility', horizon='year', unit='fraction', scope='portfolio'),
                        limits=dict(orders=[bid, dict(ask, quantity=3)], cancel=['open-1']),
                        linked=dict(group='carry', legs=[leg, dict(leg, asset='perp', side='sell')], tolerance=.01),
                        quote=dict(bid=bid, ask=ask, inventory_min=0, inventory_max=10))
        for kind, terms in examples.items():
            with self.subTest(kind=kind):
                value = strategy(kind, 'stock', 360, **terms)
                def callback(a, t, f, s, c):
                    return {'one': value}, s
                run = replay(self.root, self.bind(kind, callback)).run
                self.addCleanup(shutil.rmtree, run)
                with Book(run/'stock.sqlite', 'stock') as book:
                    rows = list(book.trace())
                    if kind == 'weight':
                        self.assertEqual(rows[0]['order']['qty'], 4)
                        self.assertGreater(book.account.position, 0)
                    else:
                        self.assertEqual(book.account.count, 0)
                        self.assertEqual(book.account.reserved, 0)
                        for row in rows:
                            record = row['targets']['one']
                            self.assertIn(kind, record['rejected'])
                            self.assertEqual(read(record['decision']), value)
        with self.assertRaisesRegex(ValueError, 'quantity'):
            strategy('position', 'stock', 60, quantity=True, unit='share')
