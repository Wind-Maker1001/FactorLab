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

    def test_sibling_risk_after_partial_sale(self):
        from decimal import Decimal
        for asset, price in [('stock', 100), ('perp', 100000)]:
            with self.subTest(asset=asset), TemporaryDirectory() as tmp:
                def decide(asset, now, forecast, state, context):
                    owner = context['instance']
                    calls.append(owner)
                    return {owner: dict(plans[owner], expires_at=now + 60)}, state

                calls = []
                instances = {k: (1, decide) for k in 'AB'}
                row = quote(price)
                with Host(Path(tmp), asset, instances) as h:
                    plans = {'A': dict(orders=[item('buy', 2, price)])}
                    self.assertTrue(h.tick(60, row, due={'A'}))
                    plans = {'A': dict(orders=[item('reduce', -2, price)]),
                             'B': dict(orders=[item('foreign', -1, price), item('cross', 1, price)])}
                    self.assertTrue(h.tick(120, row))
                    self.assertEqual([r['reason'] for r in h.order_view('B')['results']], ['sellable', 'crossing'])
                    oid, = h.portfolio.account.pending
                    self.assertEqual(h.portfolio.account.pending[oid]['reduce_only'], asset == 'perp')
                    h.portfolio.checkpoint()
                with Host(Path(tmp), asset, instances) as h:
                    p = h.portfolio
                    row['X']['volume'] = 1
                    plans = {'B': dict(cancel_oids=[oid])}
                    with self.assertRaisesRegex(ValueError, 'B: foreign cancellation'):
                        h.tick(180, row, due={'B'})
                    self.assertEqual(p.account.decision_time, 120)
                    self.assertEqual(p.account.pending[oid]['owners'], {'A': 1})
                    p.stop(181)
                    p.halt(182)
                    p.checkpoint()
                with Host(Path(tmp), asset, instances) as h:
                    p = h.portfolio
                    calls.clear()
                    self.assertFalse(h.tick(240, row))
                    self.assertFalse(calls)
                    p.cancel(oid, 241)
                    self.assertEqual(p.account.reserved, Decimal('0.05'))
                    p.clear_halt(242)
                    self.assertIn(oid, p.account.pending)
                    row['X']['volume'] = 0
                    plans = {'A': dict(cancel_oids=[oid]), 'B': dict(orders=[item('foreign', -1, price)])}
                    self.assertTrue(h.tick(300, row))
                    self.assertEqual(h.order_view('B')['results'][-1]['reason'], 'sellable')
                    self.assertEqual(p.account.positions['X'], {'A': 1})
                    self.assertEqual(p.account.count, 2)
                    self.assertFalse(p.account.pending)
                    self.assertEqual(p.account.reserved, 0)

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

    def test_settlement_contention_after_cancel_rejection(self):
        for checkpoint in (False, True):
            for fill_first in (False, True):
                with self.subTest(checkpoint=checkpoint, fill_first=fill_first), TemporaryDirectory() as tmp:
                    self.settlement_contention(Path(tmp), checkpoint, fill_first)

    def settlement_contention(self, root, checkpoint, fill_first):
        from decimal import Decimal
        from test_synthetic_orders import setup

        _, ticks, wire, adapter, _ = setup(root, 'stock', 'failed')
        accepted, live, fills = {}, {}, {}
        rows, requests = [], []

        def decide(asset, now, forecast, state, context):
            owner = context['instance']
            qty = {60: 2, 120: -2, 180: 98}.get(now, 1)
            order = item(str(now), qty, 100 if now < 180 else 99)
            return {owner: dict(orders=[order], expires_at=now + 60)}, state

        def host():
            return Host(root, 'stock', {k: (1, decide) for k in 'AB'}, adapter=adapter)

        def send(attempt):
            oid = attempt['oid']
            identity = accepted[oid] = dict(symbol='X', remote=str(len(accepted) + 1))
            live[oid] = dict(identity, filled=0, **{k: attempt[k] for k in ('qty', 'limit', 'tif', 'reduce_only')})
            return dict(wire.scope, **identity, oid=oid, kind='accept', accepted_at=now)

        def snapshot(challenge):
            qty = sum(f['qty'] for f in fills.values())
            cash = 10000 - qty * 100 - sum(Decimal(f['fee']) for f in fills.values())
            return dict(wire.opening_snapshot(challenge), through=len(rows), acceptances=accepted,
                        open_orders=live, executions=fills, positions={'X': qty} if qty else {}, cash=str(cash))

        def deliver(*events):
            for event in events:
                rows.append(dict(event, delivery=len(rows) + 1))

        wire.send = send
        wire.cancel = requests.append
        wire.account_snapshot = snapshot
        wire.reports = lambda after: rows[after:]
        wire.query_fills = lambda req: [dict(req, authoritative=True, complete=True, page=1, pages=1,
            fills=[dict(wire.scope, **fact, kind='fill', fid=fid) for fid, fact in fills.items()
                   if fact['oid'] == req['oid']])]
        with host() as h:
            now = 60
            self.assertTrue(h.tick(now, ticks, due={'A'}))
            buy, = live
            live.pop(buy)
            entry = fills['entry'] = dict(accepted[buy], oid=buy, allocation_seq=1, qty=2, price='100',
                                          fee='0.10', executed_at=120, settle_at=None)
            deliver(dict(wire.scope, **entry, kind='fill', fid='entry'),
                    dict(wire.scope, **accepted[buy], oid=buy, kind='terminal', reason='filled',
                         authoritative=True, final_cumulative=True, cumulative=2, ended_at=120))
            now = 120
            self.assertTrue(h.tick(now, ticks, due={'A'}))
            sell, = live
            h.portfolio.cancel(sell, 180)
            request, = requests
            reject = dict(request, kind='cancel_rejected', rejected_at=180)
            live[sell].update(qty=-1, filled=1)
            sale = fills['sale'] = dict(accepted[sell], oid=sell, allocation_seq=1, qty=-1, price='100',
                                        fee='0.05', executed_at=180, settle_at=300)
            fill = dict(wire.scope, **sale, kind='fill', fid='sale')
            deliver(*((fill, reject) if fill_first else (reject, fill)))
            now = 180
            self.assertTrue(h.tick(now, ticks, due={'B'}))
            self.assertNotIn('cancel_id', h.portfolio.account.pending[sell])
            if checkpoint:
                h.portfolio.checkpoint()
        for now in (240, 300, 360):
            with host() as h:
                p = h.portfolio
                a = p.account
                before = a.snapshot()
                for _ in range(2):
                    self.assertTrue(p.reconcile(now))
                    self.assertEqual(a.snapshot(), before)
                self.assertTrue(h.tick(now, ticks))
                self.assertEqual(a.positions['X'], {'A': 1})
                self.assertEqual(a.pending[sell]['qty'], -1)
                self.assertEqual(a.cash, Decimal('9899.85'))
                self.assertEqual(sum(Decimal(v) for _, v in a.unsettled), 100 if now < 300 else 0)
                self.assertEqual(a.reserved, Decimal('9706.95' if now < 300 else '9806.00'))
                self.assertEqual(a.available, Decimal('92.90' if now < 300 else '93.85'))
                for owner in 'AB':
                    result = h.order_view(owner)['results'][-1]
                    self.assertEqual(result['time'], now)
                    if now == 300 and owner == 'A':
                        self.assertEqual(result['status'], 'accepted')
                    else:
                        self.assertEqual(result['reason'], 'funds')
                if checkpoint:
                    p.checkpoint()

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
