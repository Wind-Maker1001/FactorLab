from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fl2.host import Host
from fl2.portfolio import ReportConflict
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
import simulation_backup as backup


class SlotIsolation(TestCase):
    def test_pending_pair(self):
        for unknown in ('stock', 'perp'):
            with self.subTest(unknown=unknown), TemporaryDirectory() as tmp:
                self.exercise(Path(tmp), unknown)

    def exercise(self, root, unknown):
        assets = ('stock', 'perp')
        waiting = next(a for a in assets if a != unknown)
        source, snap, out = (root/name for name in ('source', 'snapshot', 'restored'))
        source.mkdir()
        (source/'environment.json').write_text('{' + '"workload":2,"stride":{"stock":1,"perp":1}}')
        (source/'samples.jsonl').write_text('{"kind":"start","utc":1000,"offset":0}\n')
        expected = {a: dict(cash='10000', instances={'A':dict(version=1,inputs={})}) for a in assets}
        oid = 'X-60'

        def decide(market, now, *args):
            return {'A':dict(symbol='X', quantity=2, expires_at=now+60)}, {}

        def ticks(a):
            return {'X':dict(price=100 if a=='stock' else 100000,volume=2,tradable=True)}

        def open_pair(stack, path):
            return {a:stack.enter_context(Host(path,a,{'A':(1,decide)})) for a in assets}

        with ExitStack() as stack:
            hosts = open_pair(stack, source)
            pair = {a:h.portfolio for a,h in hosts.items()}
            u, w = pair[unknown], pair[waiting]
            send = u.venue.send
            def lose(*args):
                send(*args)
                raise ConnectionError
            with patch.object(u.venue,'send',lose), self.assertRaises(ConnectionError):
                hosts[unknown].tick(60,ticks(unknown))
            hosts[waiting].tick(60,ticks(waiting))
            held = []
            report = w.venue.report
            def delay(**event):
                if event['kind']=='fill':
                    held.append(event)
                else:
                    report(**event)
            with patch.object(w.venue,'report',delay):
                w.venue.trade(120,ticks(waiting))
            with w.venue.db:
                report(kind='terminal',oid=oid,cumulative=2,ended_at=120,reason='filled')
            self.assertTrue(w.reconcile(120))
            self.assertEqual(w.account.pending[oid]['status'],'AWAITING_FILLS')
            self.assertEqual(u.account.pending[oid]['status'],'UNKNOWN')
            before = {a:p.dump() for a,p in pair.items()}
            backup.backup_open_observation(source,snap,pair)
            backup.verify_open_observation(source,snap,pair)
            self.assertEqual(before,{a:p.dump() for a,p in pair.items()})
        backup.restore_dual(snap,out,expected)
        with ExitStack() as stack:
            hosts = open_pair(stack,out)
            pair = {a:h.portfolio for a,h in hosts.items()}
            self.assertEqual(before,{a:p.dump() for a,p in pair.items()})
            u, w = pair[unknown], pair[waiting]
            for p in pair.values():
                stack.enter_context(patch.object(p.venue,'send',side_effect=AssertionError))
                self.assertGreater(p.account.reserved,0)
            facts = u.venue.facts
            def conflict(cursor):
                for event in facts(cursor):
                    yield dict(event,accepted_at=61) if event['kind']=='accept' else event
            with patch.object(u.venue,'facts',conflict):
                with self.assertRaises(ReportConflict):
                    u.resume(121)
                self.assertEqual(w.dump(),before[waiting])
                with w.venue.db:
                    w.venue.report(**held[0])
                self.assertTrue(w.reconcile(121))
                self.assertEqual(w.account.position('X'),2)
                self.assertEqual(u.dump(),before[unknown])
            self.assertTrue(u.resume(121))
            u.venue.trade(180,ticks(unknown))
            self.assertTrue(u.reconcile(180))
            for p in pair.values():
                p.checkpoint()
        with ExitStack() as stack:
            for h in open_pair(stack,out).values():
                p = h.portfolio
                self.assertTrue(p.resume(181))
                self.assertEqual(p.account.position('X'),2)
                self.assertFalse(p.account.pending)
                self.assertEqual(p.account.reserved,0)
                self.assertEqual(p.account.remote_cursor,p.venue.report_tail)
                self.assertEqual(p.db.execute("select count(*) from events where json_extract(body,'$.kind')='fill'").fetchone()[0],1)
