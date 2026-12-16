from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from test_external_execution import session


OID = 'X-60'


class History(TestCase):
    def test_retimed_decision_and_mixed_ready(self):
        from fl2.portfolio import Portfolio
        from test_synthetic_orders import setup

        for asset in ('stock', 'perp'):
            with self.subTest(asset=asset), TemporaryDirectory() as tmp:
                root = Path(tmp)
                live, old, batch = (root/name for name in ('live', 'old', 'batch'))
                live.mkdir()
                _, ticks, wire, adapter, _ = setup(live, asset, 'ok')
                ticks = dict(ticks, A=ticks['X'])
                with Portfolio(live, asset, adapter=adapter):
                    pass
                shutil.copytree(live, old)
                shutil.copytree(live, batch)
                with Portfolio(batch, asset, adapter=adapter) as p:
                    with patch.object(wire, 'admission_snapshot', return_value=None):
                        self.assertFalse(p.minute(60, ticks, {'A':{'a':2}, 'X':{'b':2}}))
                    self.assertEqual(list(p.account.pending), ['A-60', OID])
                    reserved = p.account.reserved
                remote = 'X-r' if asset == 'stock' else 17
                identity = dict(symbol='X', remote=remote)
                def send(request):
                    wire.accepted.add(request['oid'])
                    return dict(wire.scope, **identity, kind='accept', oid=request['oid'], accepted_at=60)
                wire.send = send
                wire.query_fills = lambda req: [dict(req, authoritative=True, complete=True, page=1, pages=1, fills=[])]
                wire.cancel = lambda req: dict(req, kind='terminal', authoritative=True, final_cumulative=True, reason='canceled', cumulative=0, ended_at=61)
                with Portfolio(live, asset, adapter=adapter) as p:
                    self.assertTrue(p.minute(60, ticks, {'X':{'b':2}}))
                    p.cancel(OID, 61)
                    self.assertFalse(p.account.pending)
                wire.account_snapshot = lambda token: dict(wire.opening_snapshot(token),
                                                           acceptances={i:identity for i in wire.accepted})
                wire.send = self.fail
                with Portfolio(old, asset, adapter=adapter) as p:
                    self.assertFalse(p.minute(63, ticks, {'X':{'b':2}}))
                    self.assertFalse(p.account.pending)
                    self.assertLess(p.account.decision_time, 60)
                with Portfolio(batch, asset, adapter=adapter) as p:
                    self.assertFalse(p.resume(63))
                    self.assertEqual(p.account.reserved, reserved)
                    self.assertEqual([o['status'] for o in p.account.pending.values()], ['READY', 'READY'])

    def test_zero_fill_rollback(self):
        for asset in ('stock','perp'):
            for cut in ('ready','before_decision'):
                with self.subTest(asset=asset,cut=cut), TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    live = root/'live'
                    old = root/'old'
                    live.mkdir()
                    h,t,w = session(live,asset)
                    with h:
                        if cut=='ready':
                            w.admission_snapshot = None
                            self.assertFalse(h.tick(60,t))
                            self.assertEqual(h.portfolio.account.pending[OID]['status'],'READY')
                        h.portfolio.checkpoint()
                    shutil.copytree(live,old)
                    h,t,w = session(live,asset)
                    with h:
                        p = h.portfolio
                        self.assertTrue(p.resume(61) if cut=='ready' else h.tick(60,t))
                        w.history = []
                        w.cancel = lambda req:dict(w.end,cumulative=0,ended_at=62,reason='canceled')
                        p.cancel(OID,62)
                        self.assertFalse(p.account.pending)
                        self.assertEqual((p.account.cash,p.account.reserved,p._adapter._through(p.venue.db)),(10000,0,0))
                    h,t,r = session(old,asset)
                    with h:
                        p = h.portfolio
                        r.accepted = w.accepted
                        r.send = self.fail
                        self.assertFalse(p.resume(65) if cut=='ready' else h.tick(60,t))
                        self.assertEqual(p._adapter.history_results[OID],'accepted')
                        self.assertEqual(p.account.pending[OID]['status'],'READY')
                        self.assertGreater(p.account.reserved,0)
                        self.assertFalse(p.db.execute("SELECT 1 FROM events WHERE json_extract(body,'$.kind')='sending'").fetchone())
                        self.assertFalse(p.resume(66))

    def test_coverage(self):
        for asset in ('stock','perp'):
            with self.subTest(asset=asset), TemporaryDirectory() as tmp:
                h,t,w = session(Path(tmp),asset)
                with h:
                    p = h.portfolio
                    valid = w.admission_snapshot
                    w.admission_snapshot = None
                    w.send = Mock(wraps=w.send)
                    self.assertFalse(h.tick(60,t))
                    self.assertEqual(p._adapter.history_results[OID],'missing')
                    held = p.account.reserved
                    for expected,changes in [('not_found',dict(outcome='not_found')),
                                             ('stale',dict(challenge='old')),('stale',dict(through=1)),
                                             ('stale',dict(account_cut='another')),
                                             ('accepted',dict(ever_accepted=True)),
                                             ('incomplete',dict(complete=False)),
                                             ('incomplete',dict(account_lifetime=False)),
                                             ('incomplete',dict(ever_accepted=0)),
                                             *[('conflict',{k:'other'}) for k in ('venue','environment','account','oid','symbol')]]:
                        def changed(req):
                            row = valid(req)
                            row['history'].update(changes)
                            return row
                        w.admission_snapshot = changed
                        self.assertFalse(p.resume(61))
                        self.assertEqual(p._adapter.history_results[OID],expected)
                        self.assertEqual(p.account.reserved,held)
                    w.admission_snapshot = Mock(side_effect=TimeoutError)
                    self.assertFalse(p.resume(62))
                    w.send.assert_not_called()
                    w.admission_snapshot = valid
                    self.assertTrue(p.resume(63))
                    self.assertEqual(p._adapter.history_results[OID],'unused')
                    w.send.assert_called_once()
                    w.admission_snapshot = self.fail
                    w.add(w.fill)
                    w.history = w.history[:1]
                    w.cancel = lambda req:dict(w.end,reason='canceled',cumulative=1)
                    p.cancel(OID,64)
                    self.assertEqual((p.account.position('X'),p.account.reserved),(1,0))

    def test_history_crosses_deadline(self):
        for asset in ('stock','perp'):
            with self.subTest(asset=asset), TemporaryDirectory() as tmp:
                h,t,w = session(Path(tmp),asset)
                with h:
                    p = h.portfolio
                    valid = w.admission_snapshot
                    def capture(req):
                        p._adapter._clock = lambda:120_000_000_000
                        return valid(req)
                    w.admission_snapshot = capture
                    w.send = self.fail
                    h.tick(60,t)
                    self.assertEqual(p._adapter.history_results[OID],'unused')
                    self.assertFalse(p.account.pending)
                    self.assertEqual(p.account.reserved,0)
