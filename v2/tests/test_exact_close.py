import json
from contextlib import closing
from decimal import Decimal as D
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from fl2.amounts import settle
from fl2.execution import Book
from fl2.portfolio import Portfolio, ReportConflict
from fl2.venues import Venue


class ExactClose(TestCase):
    def test_legacy_cursor_at_checkpoint_not_tail(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            ticks = {'X': dict(price=10000, volume=1, tradable=True)}
            with Portfolio(root, 'perp') as p:
                p.venue.trade(60, ticks)
                self.assertTrue(p.reconcile(60))
                p.checkpoint()
                with p.db:
                    p.db.execute("UPDATE checkpoint SET body=json_remove(body,'$.exact_close_seq')")
                p.venue.trade(120, ticks)
                self.assertTrue(p.reconcile(120))
                p.venue.trade(180, ticks)
            with Portfolio(root, 'perp') as p:
                self.assertEqual((p.account.remote_cursor, p.venue.report_tail), (2, 3))
                self.assertTrue(p.reconcile(180))
                self.assertEqual(p.account.remote_cursor, 3)
                with p.db:
                    p.db.execute("UPDATE checkpoint SET body=json_set(body,'$.remote_cursor',3)")
            with self.assertRaisesRegex(ReportConflict, 'missing Pool receipt 2'):
                Portfolio(root, 'perp')

    def test_partial_then_final(self):
        cost, pnl = settle(3, D('30.0246'), -2, D('10.001'))
        self.assertEqual((cost, pnl), (D('10.0046'), D('-.018')))
        self.assertEqual(settle(1, cost, -1, D('10.001')), (0, D('-.0036')))

    def test_old_checkpoint_after_reentry(self):
        with TemporaryDirectory() as folder:
            with Portfolio(Path(folder), 'perp') as p:
                for t, (qty, price) in enumerate([(1, '10008.2'), (-1, '10000'), (1, '10000')], 1):
                    a = p.account
                    order, _ = a.independent('A', 'X', qty, D(price), a.available, 'GTC', None, 900, [])
                    oid = str(t)
                    p.append_many([dict(kind='mark', time=t, price=price, symbol='X'),
                                   dict(kind='decision', time=t, orders={oid: order}),
                                   dict(kind='sending', oid=oid), dict(kind='accept', oid=oid, remote=t),
                                   dict(kind='fill', symbol='X', oid=oid, qty=qty, price=price, fee='0', fid=oid)])
                p.checkpoint()
                old = json.loads(p.dump())
                old['exact_close_seq'] = 6
                old.update(cost={'X': '9.9982'}, cash='9999.99', realized='-0.01')
                with p.db:
                    p.db.execute('UPDATE checkpoint SET body=?', (json.dumps(old),))
            for _ in range(2):
                with Portfolio(Path(folder), 'perp') as p:
                    a = p.account
                    self.assertEqual((a.cost['X'], a.cash, a.realized), (10, D('9999.9918'), D('-.0082')))
                    self.assertEqual(D(a.snapshot()['nav']), D('9999.9918'))
                    with self.assertRaisesRegex(ValueError, 'incompatible close basis'):
                        p.restore(old.copy())
                    current = json.loads(p.dump())
                    self.assertEqual(current['exact_close_seq'], 16)
                    p.restore(current)
                    self.assertEqual(a.cost['X'], 10)
                    p.checkpoint()

    def test_whole_contract_book_venue(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)
            for t, (qty, basis, pnl) in enumerate([(2, '200.20', '0'), (-1, '100.10', '-.20'),
                                                   (-1, '0', '-.40'), (1, '100.10', '-.40')], 1):
                with Book(path / 'book.sqlite', 'perp') as b:
                    venue = Venue(path / 'venue.sqlite', 'perp')
                    with closing(venue.db):
                        order = dict(oid=str(t), qty=qty, limit='101' if qty > 0 else '99',
                                     owners={'A': abs(qty)}, send_before=900)
                        b.append(dict(kind='decision', order=order, state={}))
                        b.resume(venue, t)
                        venue.trade(dict(time=t, price='100', volume=2, tradable=True))
                        b.append_many(b.facts(venue))
                        position, cash, cost = venue.db.execute('SELECT position,cash,basis FROM balance').fetchone()
                        self.assertEqual((position, D(cash), D(cost)), (b.account.position, b.account.cash, D(basis)))
                        self.assertEqual((b.account.basis, b.account.realized), (D(basis), D(pnl)))
                        b.checkpoint()
