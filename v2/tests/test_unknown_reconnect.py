"""Accepted GTC order, lost acknowledgement, disconnected restart and catch-up."""
from decimal import Decimal as D
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch

from fl2.exchange import Exchange
from fl2.portfolio import Portfolio


class UnknownReconnect(TestCase):
    def test_accepted_during_outage(self):
        for asset in ('stock', 'perp'):
            with self.subTest(asset=asset), TemporaryDirectory() as root:
                self.exercise(root, asset)

    def exercise(self, root, asset):
        stock = asset == 'stock'
        # Both markets have exactly 100 notional per lot at these marks.
        def ticks(volume):
            return {'A': dict(price=100 if stock else 100000, volume=volume, tradable=True)}

        targets = {'A': {'one': 5}}
        oid = 'A-60'
        reserve = D('100.05' if stock else '33.39')
        with Portfolio(root, asset) as p:
            send = p.venue.send
            def lose_ack(*args):
                send(*args)
                raise ConnectionError('reply lost after commit')
            with patch.object(p.venue, 'send', side_effect=lose_ack) as attempt:
                with self.assertRaisesRegex(ConnectionError, 'reply lost'):
                    p.minute(60, ticks(5), targets)
                attempt.assert_called_once()
            cursor = p.account.remote_cursor
            self.assertEqual(p.account.pending[oid]['status'], 'UNKNOWN')
            self.assertEqual(p.account.reserved, 5*reserve)
            self.assertEqual([e['kind'] for e in p.venue.facts(cursor)], ['accept'])

        with patch.object(Exchange, 'send', side_effect=AssertionError('blind resend')):
            with Portfolio(root, asset) as p:
                p.venue.online = False
                with patch.object(p.venue, 'facts', side_effect=AssertionError('offline read')), \
                     patch.object(p.venue, 'absent', side_effect=AssertionError('offline lookup')):
                    self.assertFalse(p.resume(120))
                    self.assertFalse(p.minute(180, ticks(2), targets))
                self.assertEqual(p.venue.position('A'), 2)
                self.assertEqual(p.account.position('A'), 0)
                self.assertEqual(p.account.remote_cursor, cursor)
                self.assertEqual(p.account.pending[oid]['status'], 'UNKNOWN')
                self.assertEqual(p.account.reserved, 5*reserve)
                self.assertEqual(p.account.available, 10000-5*reserve)
                p.checkpoint()

            with Portfolio(root, asset) as p:
                self.assertEqual(p.account.pending[oid]['status'], 'UNKNOWN')
                self.assertTrue(p.resume(180))
                self.assertEqual(p.account.pending[oid]['status'], 'LIVE')
                self.assertEqual(p.account.pending[oid]['qty'], 3)
                self.assertEqual(p.account.reserved, 3*reserve)
                self.assertEqual(p.account.position('A'), 2)
                self.assertEqual(p.account.fees, D('.10'))
                self.assertTrue(p.minute(240, ticks(5), targets))
                expected = p.account.snapshot()

            with Portfolio(root, asset) as p:
                self.assertTrue(p.resume(300))
                self.assertEqual(p.account.snapshot(), expected)
                self.assertFalse(p.account.pending)
                self.assertFalse(list(p.venue.protocol.live()))
                self.assertEqual(p.account.reserved, 0)
                self.assertEqual(p.account.count, 1)
                self.assertEqual(p.venue.position('A'), 5)
                self.assertEqual(p.account.position('A'), 5)
                self.assertEqual(p.account.cash, D('9499.75' if stock else '9999.75'))
                self.assertEqual(p.account.fees, D('.25'))
                self.assertEqual(D(expected['nav']), D('9999.75'))
                reports = list(p.venue.facts(0))
                self.assertEqual(p.account.remote_cursor, reports[-1]['seq'])
                self.assertEqual([e['oid'] for e in reports if e['kind']=='accept'], [oid])
                fills = [e for e in reports if e['kind']=='fill']
                self.assertEqual([(e['oid'],e['qty']) for e in fills], [(oid,2),(oid,3)])
                self.assertEqual(len({e['fid'] for e in fills}), 2)


if __name__ == '__main__':
    main()
