from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fl2.host import status
from test_external_execution import session
from wallet_cut import compare


class WalletAhead(TestCase):
    def test_committed_acceptance_before_host_receipt(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            host, ticks, wire = session(root, 'perp')
            wire.mode = 'lost'
            with host:
                with self.assertRaises(TimeoutError):
                    host.tick(60, ticks)
                host.pause('A', 61)
                host.portfolio.stop(62)
                host.portfolio.checkpoint()

            host, _, wire = session(root, 'perp')
            wire.add(wire.ack)
            with host:
                adapter = host.portfolio._adapter
                receive = adapter.receive

                def interrupt(*args, **kwargs):
                    receive(*args, **kwargs)
                    raise InterruptedError

                with patch.object(adapter, 'receive', interrupt), self.assertRaises(InterruptedError):
                    host.portfolio.reconcile(65)

            image = dict(
                wire.opening_snapshot('s'),
                account_cut='first',
                through=1,
                acceptances={'X-60': dict(symbol='X', remote=17)},
                open_orders={
                    'X-60': dict(
                        symbol='X', remote=17, qty=2, filled=0, limit='100000.0', tif='GTC', reduce_only=False
                    )
                },
            )
            proof = wire.query_funding(dict(wire.scope, challenge='p', through=1, account_cut='first'))

            def read():
                return compare(
                    root,
                    dict(image=image, proof=proof),
                    challenge='s',
                    funding_challenge='p',
                    order_ids=['X-60'],
                )

            before = read()
            with session(root, 'perp')[0]:
                pass
            self.assertEqual(read(), before)
            local = status(root, 'perp')
            for key in ('simulation_id', 'seq', 'control', 'control_time', 'instances'):
                self.assertEqual(before[key], local[key])
            self.assertEqual(before['control'], 'STOPPED')
            self.assertTrue(before['instances']['A']['paused'])
            self.assertEqual(before['local']['scope'], wire.scope)
            self.assertEqual(
                before['local']['pending']['X-60'],
                dict(status='UNKNOWN', reserved='66.78', reserved_by_owner={'A': '66.78'}),
            )
            self.assertEqual(before['local']['reserved'], '66.78')
            self.assertEqual(before['reports'], dict(status='behind', cursor=2, tail=3))
            for key in ('through', 'account_cut', 'requested_orders', 'pending_cut'):
                self.assertNotIn(key, before)
            for key in ('wallet', 'funding', 'equity', 'unrealized', 'exchange_available'):
                self.assertEqual(before[key], dict(status='insufficient'))
            self.assertFalse(before['trading_authorized'])
            host, _, other = session(root, 'perp')
            other.add(other.ack)
            with host, patch.object(other, 'send', side_effect=AssertionError):
                self.assertTrue(host.portfolio.reconcile(66))
            after = read()
            self.assertEqual(after['wallet']['status'], 'matched', after)
            self.assertEqual(after['requested_orders']['X-60']['status'], 'LIVE')
            self.assertEqual(after['local']['reserved'], '66.78')
            self.assertEqual(after['instances'], before['instances'])
            self.assertEqual(after['control'], 'STOPPED')
            self.assertFalse(after['trading_authorized'])
