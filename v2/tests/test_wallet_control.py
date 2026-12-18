from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from fl2.host import status
from test_external_execution import session
from wallet_cut import compare


class WalletControl(TestCase):
    def test_reopened_controls(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            host, _, wire = session(root, 'perp')
            with host:
                self.assertTrue(host.portfolio.reconcile(1))
                image = wire.opening_snapshot('snapshot')
                proof = wire.query_funding(
                    dict(wire.scope, account_cut=image['account_cut'], through=0, challenge='history')
                )

            def read():
                result = compare(
                    root, dict(image=image, proof=proof), challenge='snapshot', funding_challenge='history'
                )
                expected = status(root, 'perp')
                for key in ('simulation_id', 'seq', 'control', 'control_time'):
                    self.assertEqual(result[key], expected[key])
                self.assertEqual(result['wallet']['status'], 'matched', result)
                self.assertFalse(result['trading_authorized'])
                return result

            before = read()
            self.assertEqual(before['control'], 'RUNNING')
            schedule = ['host_soak', 60, 180]
            with session(root, 'perp')[0] as host:
                host._set_paused('A', 60, True, schedule=schedule)
                host.pause('B', 61)
                host.portfolio.stop(62)
                host.portfolio.checkpoint()
            with session(root, 'perp')[0] as host:
                self.assertTrue(host.portfolio.reconcile(63))
            stopped = read()
            self.assertEqual(stopped['control'], 'STOPPED')
            self.assertEqual(stopped['instances']['A'], dict(version=1, paused=True, pause_schedule=schedule))
            self.assertEqual(stopped['instances']['B'], dict(version=1, paused=True))
            with session(root, 'perp')[0] as host:
                host.pause('A', 90)
            with session(root, 'perp')[0] as host:
                self.assertTrue(host.portfolio.reconcile(181))
            overridden = read()
            self.assertGreater(overridden['seq'], stopped['seq'])
            self.assertEqual(overridden['control'], 'STOPPED')
            self.assertEqual(overridden['instances']['A'], dict(version=1, paused=True))
            self.assertEqual(overridden['instances']['B'], stopped['instances']['B'])
            self.assertEqual(overridden['wallet'], before['wallet'])
