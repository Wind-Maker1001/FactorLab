import json
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fl2.execution import Journal
from fl2.exchange import Exchange
from fl2.host import Host
from fl2.ledger import Pool


class TerminalHistory(TestCase):
    def test_matrix(self):
        for asset in ('stock', 'perp'):
            for sign in (1, -1):
                for mode in ('no_raise', 'raised', 'closed'):
                    for boundary in ('same', 'page', 'restart'):
                        with self.subTest(asset=asset, sign=sign, mode=mode, boundary=boundary):
                            with TemporaryDirectory() as root, ExitStack() as stack:
                                self.scenario(root, stack, asset, sign, mode, boundary)

    def scenario(self, root, stack, asset, sign, mode, boundary):
        calls = []
        def decide(market, now, *args):
            calls.append(now)
            target = 4 if sign == 1 or now == 60 else 0
            return {'A': dict(symbol='X', quantity=target, expires_at=now+60)}, {}

        def tick(n):
            return {'X': dict(price=100 if asset == 'stock' else 100000, volume=n, tradable=True)}

        def reopen():
            stack.close()
            return stack.enter_context(Host(root, asset, {'A': (1, decide)}))

        def snapshot(p):
            return (json.loads(p.dump()), p.account.reserved, p.account.remote_cursor,
                    p.db.execute('SELECT seq,body FROM events ORDER BY seq').fetchall())

        h = reopen()
        h.tick(60, tick(4))
        start = 60 if sign > 0 else 120
        if sign < 0:
            h.tick(start, tick(4))
        oid = f'X-{start}'
        p = h.portfolio
        v = p.venue
        self.assertEqual(p.account.pending[oid]['qty'], sign*4)
        v.trade(start+60, tick(1))
        p.reconcile(start+60)
        held = []
        report = v.report
        def delay(**event):
            if event['kind'] == 'fill':
                held.append(event)
            else:
                report(**event)
        with patch.object(v, 'report', delay):
            v.trade(start+120, tick(1 if mode == 'closed' else 2))
        p.reconcile(start+120)
        with patch.object(v, 'report'):
            v.cancel(oid, start+121)
        term = dict(kind='terminal', oid=oid, cumulative=2, ended_at=start+121, reason='canceled')
        prefix = [term]
        if mode == 'closed':
            prefix.append(held[0])
        before = snapshot(p)
        with v.db:
            if boundary == 'page':
                for _ in range(256-len(prefix)):
                    v.report(kind='mark', symbol='X', price=str(tick(1)['X']['price']), time=start+120)
            for event in prefix:
                v.report(**event)
        if boundary == 'restart':
            self.assertTrue(p.reconcile(start+121))
            p.checkpoint()
            p = reopen().portfolio
            v = p.venue
            before = snapshot(p)
        with v.db:
            if mode == 'closed':
                v.report(**term)
                v.report(**dict(term, cumulative=3))
            else:
                if mode == 'raised':
                    v.report(**dict(term, cumulative=3))
                v.report(**held[0])
        if mode != 'raised':
            error = 'conflicting closed order' if mode == 'closed' else 'fill exceeds terminal'
            with self.assertRaisesRegex(ValueError, error):
                p.reconcile(start+122)
            if boundary == 'page':
                self.assertEqual(p.account.remote_cursor, before[2]+256)
                rows = snapshot(p)[3]
                self.assertEqual(len(rows), len(before[3])+256)
                self.assertEqual(rows[:len(before[3])], before[3])
                if mode == 'closed':
                    self.assertNotIn(oid, p.account.pending)
                else:
                    self.assertEqual(p.account.pending[oid]['terminal'], 2)
                    self.assertEqual(p.account.reserved, before[1])
            else:
                self.assertEqual(snapshot(p), before)
            saved = snapshot(p)
            p.checkpoint()
            p = reopen().portfolio
            v = p.venue
            with self.assertRaisesRegex(ValueError, error):
                p.resume(start+123)
            self.assertEqual(snapshot(p), saved)
            # Replace only the unconsumed synthetic conflict.
            with v.db:
                if mode == 'closed':
                    v.db.execute('UPDATE reports SET body=? WHERE seq=?', (json.dumps(term), v.report_tail))
                else:
                    v.db.execute('UPDATE reports SET body=? WHERE seq=?', (json.dumps(dict(term, cumulative=3)), v.report_tail))
                    v.report(**held[0])
        self.assertTrue(p.resume(start+124))
        self.assertNotIn(oid, p.account.pending)
        self.assertEqual(p.account.reserved, 0)
        self.assertEqual(p.account.position('X'), v.position('X'))
        self.assertEqual(p.account.remote_cursor, v.report_tail)
        saved = snapshot(p)
        p = reopen().portfolio
        self.assertTrue(p.resume(start+125))
        self.assertEqual(snapshot(p), saved)
        self.assertEqual(calls, [60] if sign > 0 else [60, 120])

    def test_legacy_full_and_zero(self):
        for asset in ('stock', 'perp'):
            with TemporaryDirectory() as tmp:
                root = Path(tmp)
                with Journal(root/f'{asset}-pool.sqlite', Pool(asset, 10000)) as j:
                    j.append(dict(kind='opening', cash='10000'))
                    Exchange(root/f'{asset}-market.sqlite', j.account.market).db.close()
                def strategy(m, now, *args):
                    return {'A': dict(symbol='X', quantity=1, expires_at=now+60)}, {}
                def host():
                    return Host(root, asset, {'A': (1, strategy)})
                ticks = {'X': dict(price=100 if asset=='stock' else 100000, volume=1, tradable=True)}
                with host() as h:
                    h.tick(60, ticks)
                    p = h.portfolio
                    p.venue.cancel('X-60', 61)
                    h.tick(120, ticks)
                    p.venue.trade(180, ticks)
                    p.reconcile(180)
                    self.assertFalse(p.account.pending)
                    p.checkpoint()
                with host() as h:
                    p = h.portfolio
                    self.assertIsNone(p.account.simulation_id)
                    with p.venue.db:
                        for oid, qty in [('X-60', 0), ('X-120', 1)]:
                            p.venue.report(kind='terminal', oid=oid, cumulative=qty, ended_at=181, reason='canceled')
                    self.assertTrue(p.reconcile(181))
                    with p.venue.db:
                        p.venue.report(kind='terminal', oid='X-120', cumulative=0, ended_at=182, reason='canceled')
                    with self.assertRaisesRegex(ValueError, 'conflicting closed order'):
                        p.reconcile(182)
