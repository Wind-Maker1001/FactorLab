from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from fl2.host import Host


def item(key, qty, limit):
    return dict(symbol='X', key=key, qty=qty, limit=limit)


def quote(price, tradable=True):
    return {'X': dict(price=price, volume=2, tradable=tradable)}


class OrderResults(TestCase):
    def test_pricing_and_cursor(self):
        def decide(asset, now, forecast, state, context):
            seen.extend(context['order_view']['results'])
            return {'A': dict(orders=orders, expires_at=now+60)}, state

        decide.order_view = True
        for asset, price in [('stock', 100), ('perp', 100000)]:
            with self.subTest(asset=asset), TemporaryDirectory() as tmp:
                seen = []
                orders = [item('buy', 2, price), item('buy', 1, price//2), item('large', 10000, price)]
                with Host(Path(tmp), asset, {'A': (1, decide)}) as h:
                    self.assertTrue(h.tick(60, quote(price)))
                    first = h.order_view('A')['results']
                    self.assertEqual([r['index'] for r in first], [0, 1, 2])
                    self.assertEqual(first[0]['oid'], first[1]['existing_oid'])
                    self.assertNotIn('oid', first[1])
                    self.assertEqual([r.get('reason') for r in first], [None, 'active_key', 'funds'])
                    h.portfolio.checkpoint()
                with Host(Path(tmp), asset, {'A': (1, decide)}) as h:
                    orders = [item('sell', -1, 1), item('excess', -2, 1)]
                    self.assertTrue(h.tick(120, quote(price)))
                    self.assertEqual(tuple(seen), first)
                    sell, excess = h.order_view('A')['results']
                    self.assertEqual(sell['status'], 'accepted')
                    self.assertEqual(excess['reason'], 'sellable')

    def test_partial_sale_at_settlement_cut(self):
        for settle_at in (180, 240):
            with self.subTest(settle_at=settle_at), TemporaryDirectory() as tmp:
                def decide(asset, now, forecast, state, context):
                    owner = context['instance']
                    if now == 180:
                        plan = dict(cancel_oids=[oid]) if owner == 'A' else dict(orders=[item('buy', 99, 99)])
                    else:
                        plan = dict(orders=[item('buy', 2, 100) if now == 60 else item('sell', -2, 100)])
                    return {owner: dict(plan, expires_at=now + 60)}, state

                instances = {k: (1, decide) for k in 'AB'}
                with Host(Path(tmp), 'stock', instances) as h:
                    for now in (60, 120):
                        self.assertTrue(h.tick(now, quote(100), due={'A'}))
                    oid, = h.portfolio.account.pending
                    h.portfolio.checkpoint()
                with Host(Path(tmp), 'stock', instances) as h:
                    p = h.portfolio
                    row = quote(100)
                    row['X'].update(volume=1, settle_at=settle_at)
                    self.assertTrue(h.tick(180, row))
                    result, = h.order_view('B')['results']
                    self.assertEqual(result.get('reason'), None if settle_at == 180 else 'funds')
                    self.assertNotIn(oid, p.account.pending)
                with Host(Path(tmp), 'stock', instances) as h:
                    p = h.portfolio
                    self.assertEqual(p.account.positions['X'], {'A': 1})
                    self.assertEqual(bool(p.account.unsettled), settle_at == 240)
                    self.assertEqual([o['owners'] for o in p.account.pending.values()],
                                     [{'B': 99}] if settle_at == 180 else [])

    def test_cutoffs_and_shortcuts(self):
        for asset, price in [('stock', 100), ('perp', 100000)]:
            with self.subTest(asset=asset), TemporaryDirectory() as tmp:
                orders = [item('held', 1, price//2)]
                def decide(*args):
                    return {'A': dict(orders=orders, expires_at=600)}, {}
                with Host(Path(tmp), asset, {'A': (1, decide)}) as h:
                    p = h.portfolio
                    self.assertTrue(h.tick(60, quote(price)))
                    for tradable, key in [(True, 'held'), (False, 'other')]:
                        for qty, limit in [(0, price), (1, -1), (1, '1.001')]:
                            orders = [item('new', 1, price), item(key, qty, limit)]
                            with self.assertRaises(ValueError):
                                h.tick(120 if tradable else 180, quote(price, tradable))
                            self.assertEqual(p.account.decision_time, 60)
                            self.assertEqual(list(p.account.pending), ['X-60-0'])
                    for t, field in [(240, 'send_before'), (300, 'end')]:
                        p.minute(t, quote(price), {}, intents={'A': [item('fresh', 1, price)]}, **{field: t})
                    results = h.order_view('A')['results']
                    self.assertEqual([(r['time'], r['reason']) for r in results[1:]],
                                     [(240, 'expired'), (300, 'expired')])
                    if asset == 'perp':
                        p.minute(360, quote(price), {}, intents={'A': [item('tiny', 1, 1)]})
                        self.assertEqual(h.order_view('A')['results'][-1]['reason'], 'minimum')
