import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
from simulation_backup import backup_dual, backup_open_observation, verify_open_observation
from test_external_execution import session, Host


class ExternalBoundary(TestCase):
    def test_simulation_snapshot_excludes_external_writer(self):
        for asset, other in [('stock', 'perp'), ('perp', 'stock')]:
            with TemporaryDirectory() as tmp:
                root = Path(tmp)
                target = root / 'snapshot'
                h, ticks, wire = session(root, asset)
                with h, Host(root, other, {'A': (1, lambda *args: ({}, {}))}) as simulated:
                    h.tick(60, ticks)
                    opened = {asset:h.portfolio, other:simulated.portfolio}
                    for action in (backup_open_observation, verify_open_observation):
                        with self.assertRaisesRegex(ValueError, 'external venue'):
                            action(root, target, opened)
                        self.assertFalse(target.exists())
                with self.assertRaisesRegex(ValueError, 'adapter scope mismatch'):
                    backup_dual(root, target)
                self.assertFalse(target.exists())

    def test_query_status_is_not_account_sync_status(self):
        for asset in ('stock', 'perp'):
            with TemporaryDirectory() as tmp:
                h, ticks, w = session(Path(tmp), asset)
                with h:
                    h.tick(60, ticks)
                    p = h.portfolio
                    w.cancel = Mock(return_value=None)
                    w.send = Mock(side_effect=TimeoutError)
                    with self.assertRaises(TimeoutError):
                        p.minute(120, {'Y':ticks['Y'], 'Z':ticks['Y']}, {'Y':{'B':2}, 'Z':{'A':2}})
                    p.cancel('X-60', 120)
                    w.send = w.cancel = self.fail
                    w.query = Mock(wraps=w.query)
                    cancel_id = p.account.pending['X-60']['cancel_id']
                    w.query_cancel = Mock(side_effect=TimeoutError)
                    w.history = [dict(w.fill, oid='Y-120', symbol='Y', fid='Y-f',
                                      remote='Y-r' if asset=='stock' else 18, executed_at=121)]
                    w.add(dict(w.ack, oid='Y-120', symbol='Y', remote='Y-r' if asset=='stock' else 18,
                               accepted_at=120), dict(w.fill, oid='Y-120', symbol='Y', fid='Y-f',
                                                       remote='Y-r' if asset=='stock' else 18, executed_at=121))
                    reserve = p.account.reserved
                    p.venue.online = False
                    self.assertEqual(p.recover_cancel('X-60',122), 'unavailable')
                    self.assertEqual(p.account.reserved, reserve)
                    w.query_cancel.assert_not_called()
                    w.query.assert_not_called()
                    p.venue.online = True
                    self.assertEqual(p.recover_cancel('X-60',123), 'unavailable')
                    w.query.assert_called_once_with('Y', 'Y-120')
                    w.query_cancel.assert_called_once()
                    self.assertEqual(p.account.position('Y'), 1)
                    self.assertEqual(p.account.reserved, reserve*5/6)
                    self.assertEqual(p.account.pending['Z-120']['status'], 'READY')
                    self.assertEqual(p.account.pending['X-60']['cancel_id'], cancel_id)
