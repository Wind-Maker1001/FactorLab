import json
from decimal import Decimal as D, localcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from fl2.execution import Book
from fl2.portfolio import Portfolio, ReportConflict


def trade(p, t, qty, fee, owners=None):
    a = p.account
    price = '10.00' if a.asset == 'stock' else '10000.0'
    oid = str(t)
    order, _ = a.independent('A', 'X', qty, D(price), a.available, 'GTC', None, 900, [])
    if owners:
        order['owners'] = owners
    p.append_many(
        [
            dict(kind='mark', time=t, symbol='X', price=price),
            dict(kind='decision', time=t, orders={oid: order}),
            dict(kind='sending', oid=oid),
        ]
    )
    with p.venue.db:
        p.venue.report(kind='accept', oid=oid, symbol='X', remote=t, accepted_at=t)
        p.venue.report(
            kind='fill',
            symbol='X',
            oid=oid,
            fid=oid,
            qty=qty,
            price=price,
            fee=fee,
            executed_at=t,
            settle_at=None,
        )
    if not p.reconcile(t):
        raise AssertionError('report not consumed')


class ExactFlows(TestCase):
    def test_report_round_trip(self):
        for asset in ('stock', 'perp'):
            with self.subTest(asset=asset), TemporaryDirectory() as folder, localcontext() as ctx:
                ctx.prec = 4
                root = Path(folder)
                with Portfolio(root, asset) as p:
                    trade(p, 60, 1, '.006')
                    self.assertEqual(p.account.flows['A'], D('-10.006'))
                    p.checkpoint()
                with Portfolio(root, asset) as p:
                    trade(p, 120, -1, '0.0060')
                with Portfolio(root, asset) as p:
                    self.assertEqual(p.account.cash, D('9999.988'))
                    self.assertEqual(p.account.fees, D('.012'))
                    self.assertEqual(p.account.flows, {'A': D('-.012')})

    def test_shared(self):
        for fee, a, b in [
            ('0.0100', '.01', '0'),
            ('0.005', '.003', '.002'),
            ('0.00500', '.003', '.002'),
            ('1E-8', '.00000001', '0'),
        ]:
            with self.subTest(fee=fee), TemporaryDirectory() as folder:
                with Portfolio(Path(folder), 'perp') as p:
                    trade(p, 60, 2, fee, {'B': 1, 'A': 1})
                    self.assertEqual(p.account.flows, {'A': -10 - D(a), 'B': -10 - D(b)})
                    with p.venue.db:
                        p.venue.report(kind='funding', symbol='X', amount='-.003')
                    self.assertTrue(p.reconcile(61))
                    self.assertEqual(p.account.flows, {'A': D('-9.998') - D(a), 'B': D('-9.999') - D(b)})

    def test_unowned_legacy_charge(self):
        with TemporaryDirectory() as folder:
            with Portfolio(Path(folder), 'perp') as p:
                with p.venue.db:
                    p.venue.report(kind='funding', symbol='X', amount='.003')
                self.assertTrue(p.reconcile(60))
                self.assertEqual(p.account.cash, D('9999.997'))
                self.assertEqual(p.account.flows, {})

    def test_partial_fee_and_rebate(self):
        with TemporaryDirectory() as folder:
            with Book(Path(folder) / 'book.sqlite', 'stock') as b:
                b.append(
                    dict(
                        kind='decision',
                        state={},
                        order=dict(oid='x', qty=5, limit='10', owners={'A': 2, 'B': 3}, send_before=900),
                    )
                )
                b.append(dict(kind='fill', oid='x', fid='1', qty=2, price='10', fee='.005'))
                self.assertEqual(b.account.flows, {'A': D('-10.003'), 'B': D('-10.002')})
                b.append(dict(kind='fill', oid='x', fid='2', qty=1, price='10', fee='-.00004'))
                self.assertEqual(b.account.flows, {'A': D('-10.003'), 'B': D('-20.00196')})

    def test_legacy_and_downgrade(self):
        for stale in (None, 1):
            with self.subTest(stale=stale), TemporaryDirectory() as folder:
                root = Path(folder)
                with Portfolio(root, 'stock') as p:
                    trade(p, 60, 1, '.006')
                    p.checkpoint()
                    old = json.loads(p.dump())
                    old['flows']['A'] = '-10.00'
                    if stale is None:
                        old.pop('exact_flow_seq')
                    else:
                        old['exact_flow_seq'] = stale
                    with p.db:
                        p.db.execute('UPDATE checkpoint SET body=?', (json.dumps(old),))
                    trade(p, 120, -1, '.006')
                with Portfolio(root, 'stock') as p:
                    self.assertEqual(p.account.flows, {'A': D('-.012')})
                    with self.assertRaisesRegex(ValueError, 'owner flows'):
                        p.restore(old.copy())
                    with p.db:
                        p.db.execute("UPDATE checkpoint SET body=json_set(body,'$.remote_cursor',3)")
                with self.assertRaises(ReportConflict):
                    Portfolio(root, 'stock')

    def test_book(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'book.sqlite'
            with Book(path, 'stock') as b:
                b.append(
                    dict(
                        kind='decision',
                        state={},
                        order=dict(oid='x', qty=3, limit='10', owners={'A': 1, 'B': 2}, send_before=900),
                    )
                )
                b.append(dict(kind='fill', oid='x', fid='1', qty=3, price='10', fee='.004'))
                b.checkpoint()
            with Book(path, 'stock') as b:
                self.assertEqual(b.account.flows, {'A': D('-10.001'), 'B': D('-20.003')})
