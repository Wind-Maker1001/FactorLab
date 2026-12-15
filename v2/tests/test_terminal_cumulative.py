import json
from decimal import Decimal
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fl2.host import Host
from fl2.ledger import Account


class TerminalCumulative(TestCase):
    def test_recovery(self):
        for asset in ('stock', 'perp'):
            for case in ('filled', 'terminal', 'upper', 'increase'):
                with self.subTest(asset=asset, case=case), TemporaryDirectory() as root:
                    self.recover(root, asset, case)

    def recover(self, root, asset, case):
        oid = 'X-60'
        calls, sends, delayed = [], [], []
        ticks = {'X': dict(price=100 if asset == 'stock' else 100000, volume=1, tradable=True)}
        unit = Decimal('100.05' if asset == 'stock' else '33.39')
        size = 4 if case == 'increase' else 3

        def strategy(market, now, forecast, state, config):
            calls.append(now)
            return {'A': dict(symbol='X', quantity=size, expires_at=now+60)}, {}

        def host():
            return Host(root, asset, {'A': (1, strategy)})

        def snapshot(p):
            a = p.account
            return (json.loads(p.dump()), a.reserved, a.position('X'), a.remote_cursor,
                    p.db.execute('SELECT seq,body FROM events ORDER BY seq').fetchall())

        with host() as h:
            p = h.portfolio
            send = p.venue.send

            def lost(*args):
                sends.append(args[0])
                send(*args)
                raise ConnectionError

            with patch.object(p.venue, 'send', lost), self.assertRaises(ConnectionError):
                h.tick(60, ticks)
            self.assertEqual(p.account.pending[oid]['status'], 'UNKNOWN')
            p.venue.trade(120, ticks)
            p.checkpoint()

        with host() as h:
            p = h.portfolio
            v = p.venue
            with patch.object(v, 'send', side_effect=AssertionError):
                self.assertTrue(p.resume(120))
            report = v.report

            def delay(**event):
                if event['kind'] == 'fill':
                    delayed.append(event)
                else:
                    report(**event)

            with patch.object(v, 'report', delay):
                v.trade(180, ticks)
                if case == 'increase':
                    v.trade(200, ticks)
            self.assertTrue(p.reconcile(200))
            v.cancel(oid, 201)
            seq = v.report_tail
            terminal, = v.facts(seq-1)
            terminal.pop('seq')
            self.assertEqual(terminal['cumulative'], size-1)
            if case in ('terminal', 'increase'):
                first = dict(terminal, cumulative=2)
                with v.db:
                    v.db.execute('UPDATE reports SET body=? WHERE seq=?', (json.dumps(first), seq))
                self.assertTrue(p.reconcile(201))
                self.assertEqual(p.account.pending[oid]['status'], 'AWAITING_FILLS')
                with v.db:
                    v.report(**first)
                    v.report(**terminal)
                self.assertTrue(p.resume(202))
                self.assertEqual(p.account.pending[oid]['terminal'], size-1)
                with v.db:
                    v.report(**terminal)
                    v.report(**terminal)
                seq = v.report_tail
            bad = {'filled': 0, 'terminal': 1, 'upper': size+1, 'increase': 2}[case]
            with v.db:
                v.db.execute('UPDATE reports SET body=? WHERE seq=?', (json.dumps(dict(terminal, cumulative=bad)), seq))
            p.checkpoint()
            before = snapshot(p)
            self.assertEqual(before[1:3], (unit*(size-1), 1))
            with self.assertRaisesRegex(ValueError, 'terminal cumulative'):
                p.reconcile(203)
            self.assertEqual(snapshot(p), before)

        with host() as h:
            p = h.portfolio
            v = p.venue
            with self.assertRaisesRegex(ValueError, 'terminal cumulative'):
                h.tick(240, ticks)
            self.assertEqual(snapshot(p), before)
            with v.db:
                v.db.execute('UPDATE reports SET body=? WHERE seq=?', (json.dumps(terminal), seq))
                for fill in delayed:
                    v.report(**fill)
                    v.report(**fill)
            with patch.object(v, 'send', side_effect=AssertionError):
                self.assertTrue(p.resume(241))
                self.assertTrue(p.resume(241))
            p.checkpoint()

        with host() as h:
            p = h.portfolio
            a = p.account
            self.assertTrue(p.reconcile(242))
            self.assertEqual(a.remote_cursor, p.venue.report_tail)
            self.assertEqual(a.position('X'), size-1)
            self.assertEqual(a.position('X'), p.venue.position('X'))
            self.assertEqual(a.fees, Decimal('.05')*(size-1))
            self.assertEqual((a.pending, a.reserved, a.count, calls, sends), ({}, 0, 1, [60], [oid]))

    def test_legacy_partial_cancel(self):
        for asset in ('stock', 'perp'):
            a = Account(asset)
            a.order('x', 3, '100')
            a.fill('x', 'f', 1, '100', '0.05')
            a.cancel('x')
            self.assertEqual((a.position, a.reserved), (1, 0))
