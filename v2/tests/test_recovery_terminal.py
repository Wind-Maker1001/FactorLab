from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

from test_external_execution import session


class RecoveryTerminal(TestCase):
    def test_query_cut(self):
        for asset in ('stock', 'perp'):
            for branch in ('cancel',):
                for mode in ('missing', 'provisional', 'upper', 'boolean', 'stale', 'closed', 'late', 'offline'):
                    with self.subTest(asset=asset, branch=branch, mode=mode), TemporaryDirectory() as tmp:
                        h, ticks, w = session(Path(tmp), asset)
                        with h:
                            self.assertTrue(h.tick(60, ticks))
                            p = h.portfolio
                            a = p.account
                            oid = 'X-60'
                            if branch == 'cancel':
                                w.cancel = lambda req: None
                                p.cancel(oid, 61)
                            w.send = w.cancel = self.fail
                            before = p.venue.report_tail
                            reserved = a.reserved
                            def query(req):
                                reply = dict(req, kind='terminal', ended_at=64, reason='canceled',
                                             cumulative=0, authoritative=True)
                                if mode != 'missing':
                                    reply['final_cumulative'] = mode != 'provisional'
                                if mode == 'upper':
                                    reply['cumulative'] = 3
                                if mode == 'boolean':
                                    reply['cumulative'] = False
                                if mode == 'stale':
                                    w.add(w.fill)
                                if mode == 'closed':
                                    w.add(dict(w.end, cumulative=0, reason='expired'))
                                if mode == 'late':
                                    reply['cumulative'] = 1
                                if mode == 'offline':
                                    p.venue.online = False
                                return reply
                            w.history = [] if mode == 'closed' else w.history[:1]
                            capture = Mock(side_effect=query)
                            setattr(w, 'query_' + branch, capture)
                            if mode == 'closed':
                                with self.assertRaisesRegex(ValueError, 'conflicting cancellation terminal'):
                                    p.recover_cancel(oid, 65)
                                self.assertEqual(a.reserved, reserved)
                                self.assertEqual(p.venue.report_tail, before)
                                self.assertIn('cancel_id', a.pending[oid])
                                continue
                            result = getattr(p, 'recover_' + branch)(oid, 65)
                            capture.assert_called_once()
                            expected = {'missing':'unverified', 'provisional':'unverified',
                                        'late':'terminal', 'offline':'unavailable'}.get(mode, 'conflict')
                            self.assertEqual(result, expected)
                            self.assertEqual(a.remote_cursor, before + int(mode in ('stale', 'late')))
                            self.assertEqual(p.venue.report_tail, a.remote_cursor)
                            if mode == 'late':
                                self.assertEqual(a.pending[oid]['status'], 'AWAITING_FILLS')
                                self.assertEqual(a.reserved, reserved)
                                w.add(w.fill, w.fill)
                                self.assertTrue(p.reconcile(66))
                                self.assertFalse(a.pending)
                                self.assertEqual(a.position('X'), 1)
                            else:
                                self.assertEqual(a.pending[oid]['status'], 'LIVE')
                                self.assertEqual('cancel_id' in a.pending[oid], branch == 'cancel')
                                self.assertEqual(a.reserved, reserved / 2 if mode == 'stale' else reserved)
