from decimal import Decimal
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

from test_external_execution import session
from test_cancel_attempt import OID, interrupt


def crash(root, asset, mode):
    if mode == 'after':
        interrupt(root, asset, mode)
    h, ticks, wire = session(root, asset)
    h.tick(60, ticks)
    h.portfolio._adapter.cancel = lambda *args: os._exit(71)
    h.portfolio.cancel(OID, 61)


class Recovery(TestCase):
    def test_terminal_identity_and_race(self):
        for asset in ('stock', 'perp'):
            for stale in (True, False):
                with self.subTest(asset=asset, stale=stale), TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    h, ticks, w = session(root, asset)
                    with h:
                        h.tick(60, ticks)
                        p = h.portfolio
                        reserve = p.account.reserved
                        attempts = []
                        def cancel(request):
                            attempts.append(request)
                            if len(attempts) == 1:
                                return dict(request, kind='cancel_rejected', rejected_at=61)
                            end = dict(request, kind='terminal', reason='canceled', cumulative=0,
                                       ended_at=62, authoritative=True, final_cumulative=True)
                            w.history = []
                            if stale:
                                w.add(dict(end, cancel_id=attempts[0]['cancel_id']))
                            else:
                                w.add(dict(end, reason='expired'))
                                return end
                        w.cancel = cancel
                        p.cancel(OID, 61)
                        with self.assertRaises(ValueError):
                            p.cancel(OID, 62)
                        self.assertEqual(p.account.reserved, reserve)
                        self.assertEqual(p._adapter.cut(p.venue)[1], 0)
                    again, _, wire = session(root, asset)
                    wire.history, wire.rows = [], w.rows
                    with again:
                        p = again.portfolio
                        with self.assertRaises(ValueError):
                            p.resume(63)
                        self.assertEqual(p.account.pending[OID]['cancel_id'], attempts[1]['cancel_id'])
                        self.assertEqual(p.account.reserved, reserve)
                        self.assertEqual(p._adapter.cut(p.venue)[1], 0)

    def test_terminal_delivery(self):
        for asset in ('stock', 'perp'):
            for explicit in (False, True):
                with self.subTest(asset=asset, explicit=explicit), TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    h, ticks, w = session(root, asset)
                    with h:
                        h.tick(60, ticks)
                        p = h.portfolio
                        attempts = []
                        w.cancel = attempts.append
                        p.cancel(OID, 61)
                        w.history = []
                        end = dict(w.end, cumulative=0, reason='canceled')
                        if explicit:
                            end.update(attempts[0])
                        reserve, tail = p.account.reserved, p.venue.report_tail
                        for change in (dict(reason='expired'), dict(ended_at=end['ended_at'] + 1)):
                            w.rows.clear()
                            w.add(end, dict(end, **change))
                            with self.assertRaisesRegex(ValueError, 'conflicting cancellation terminal'):
                                p.reconcile(65)
                            self.assertEqual((p.venue.report_tail, p.account.reserved), (tail, reserve))
                            self.assertEqual(p._adapter.cut(p.venue)[1], 0)
                        w.rows.clear()
                        w.add(end, end)
                        p.reconcile(66)
                        self.assertEqual(p.account.reserved, 0)
                        self.assertEqual(p._adapter.cut(p.venue)[1], 2)
                    again, _, wire = session(root, asset)
                    with again:
                        p = again.portfolio
                        wire.history, wire.rows = [], w.rows.copy()
                        wire.add(dict(end, reason='expired'))
                        with self.assertRaises(ValueError):
                            p.reconcile(67)
                        self.assertEqual(p._adapter.cut(p.venue)[1], 2)
                        wire.rows.pop()
                        wire.add(end)
                        p.reconcile(68)
                        self.assertEqual(p._adapter.cut(p.venue)[1], 3)
                        self.assertEqual([e['kind'] for e in p.venue.facts(tail)], ['terminal', 'duplicate', 'duplicate'])

    def test_recovery(self):
        for asset, unit in [('stock', Decimal('100.05')), ('perp', Decimal('33.39'))]:
            for rc, mode in enumerate(('before', 'after'), 71):
                with self.subTest(asset=asset, mode=mode), TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    proc = subprocess.run([sys.executable, '-B', str(Path(__file__).resolve()), tmp, asset, mode])
                    self.assertEqual(proc.returncode, rc)
                    h, _, w = session(root, asset)
                    attempts = []
                    w.cancel = attempts.append
                    with h:
                        p = h.portfolio
                        first = dict(w.scope, oid=OID, symbol='X', remote=w.ack['remote'],
                                     cancel_id=p.account.pending[OID]['cancel_id'])
                        def query(row):
                            w.query_cancel = Mock(return_value=row)
                            return p.recover_cancel(OID, 65)
                        cursor = p.account.remote_cursor
                        w.query_cancel = Mock(side_effect=TimeoutError)
                        self.assertEqual(p.recover_cancel(OID, 64), 'unavailable')
                        w.query_cancel.assert_called_once_with(first)
                        for kind in ('live', 'partial', 'not_found', 'pending'):
                            self.assertEqual(query(dict(first, kind=kind, authoritative=True)), kind)
                        proof = dict(first, kind='cancel_not_accepted', observed_at=65,
                                     authoritative=True, accepted=False, will_execute=False)
                        for key in ('authoritative', 'accepted', 'will_execute'):
                            weak = proof.copy()
                            del weak[key]
                            self.assertEqual(query(weak), 'unverified')
                        for key in first:
                            with self.assertRaises(ValueError):
                                query(dict(proof, **{key:'other'}))
                        self.assertEqual(query(dict(w.end, cancel_id=first['cancel_id'], authoritative=False)), 'unverified')
                        p.cancel(OID, 65)
                        self.assertEqual(attempts, [])
                        self.assertEqual(p.account.remote_cursor, cursor)
                        self.assertEqual(p.account.reserved, unit*2)
                        if mode == 'after':
                            w.history = w.history[:1]
                            w.add(w.fill)
                            self.assertEqual(query(dict(first, kind='partial')), 'partial')
                            self.assertEqual(p.account.reserved, unit)
                            proof = dict(first, kind='cancel_rejected', authoritative=True, rejected_at=65)
                        self.assertEqual(query(proof), proof['kind'])
                        self.assertNotIn('cancel_id', p.account.pending[OID])
                        self.assertFalse(attempts)
                    h, _, r = session(root, asset)
                    r.rows = w.rows.copy()
                    r.history = r.history[:1]
                    r.cancel = attempts.append
                    with h:
                        p = h.portfolio
                        p.cancel(OID, 66)
                        second, = attempts
                        self.assertNotEqual(first['cancel_id'], second['cancel_id'])
                        end = dict(second, kind='terminal', reason='canceled', cumulative=1,
                                   ended_at=67, authoritative=True, final_cumulative=True)
                        for stale in (proof, dict(end, cancel_id=first['cancel_id'])):
                            r.query_cancel = lambda request: stale
                            with self.assertRaises(ValueError):
                                p.recover_cancel(OID, 68)
                            p.cancel(OID, 68)
                        self.assertEqual(len(attempts), 1)
                        r.query_cancel = Mock(return_value=end)
                        self.assertEqual(p.recover_cancel(OID, 69), 'terminal')
                        r.query_cancel.assert_called_once_with(second)
                        p.checkpoint()
                    h, _, last = session(root, asset)
                    last.rows = r.rows.copy()
                    last.history = last.history[:1]
                    last.add(end, end)
                    last.cancel = last.query_cancel = self.fail
                    with h:
                        p = h.portfolio
                        self.assertEqual(p.recover_cancel(OID, 70), 'inactive')
                        if mode == 'before':
                            self.assertEqual(p.account.pending[OID]['status'], 'AWAITING_FILLS')
                            self.assertEqual(p.account.reserved, unit*2)
                        last.add(last.fill, last.fill, end)
                        p.cancel(OID, 71)
                        self.assertEqual((p.account.position('X'), p.account.fees), (1, Decimal('.05')))
                        self.assertEqual(p.account.reserved, 0)
                        self.assertFalse(p.account.pending)


if __name__ == '__main__':
    crash(Path(sys.argv[1]), *sys.argv[2:])
