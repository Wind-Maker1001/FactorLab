import asyncio
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fl2.exchange import Exchange
from fl2.host import Host

sys.path.insert(0, str(Path(__file__).parents[2] / 'tools'))
try:
    from host_soak import run
    from offline_dispatch import dispatch
    from soak_summary import summarize
finally:
    sys.path.pop(0)


class Gap(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)/'run'
        self.now = 0

    async def until(self, deadline):
        self.now = deadline

    def drive(self, restart=False):
        return asyncio.run(run(self.root,8,interval=1,recover_every=2,restart=restart,
                               clock=lambda:self.now,until=self.until))

    def drop(self, once):
        original = Exchange.facts
        lost = set()
        def facts(venue,after):
            for e in original(venue,after):
                if e['kind']=='fill' and (not lost or (not once and e['fid'] in lost)):
                    lost.add(e['fid'])
                    continue
                yield e
        return patch.object(Exchange,'facts',facts)

    def test_one_missing_fill_at_verification(self):
        with self.drop(True):
            result = self.drive()
        self.assertEqual(result,summarize(self.root))
        self.assertTrue(result['recovery_consistent'])
        m = result['markets']['perp']
        self.assertEqual((m['actual'],m['missed'],m['report_gaps']),(7,1,1))
        self.assertEqual(m['missed_by_reason']['report_gap'],1)

    def test_persistent_then_restart(self):
        with self.drop(False):
            result = self.drive()
            self.assertEqual((result['status'],result['executed']),('fragment',8))
            self.assertIsNone(result['recovery_consistent'])
            self.assertEqual(result['pending_report_gaps'],['perp'])
            self.assertEqual(result['recovery_incomplete']['perp'],4)
            self.assertFalse((self.root/'summary.json').exists())
            self.assertIsNone(self.drive(True)['recovery_consistent'])
        final = self.drive(True)
        self.assertTrue(final['recovery_consistent'])
        self.assertEqual(final['status'],'complete')
        self.assertEqual(final['markets'],result['markets'])
        self.assertEqual(final['executed'],8)
        self.assertEqual(final['pending_report_gaps'],[])
        self.assertEqual(final,summarize(self.root))

    def test_gap_between_checks(self):
        original = self.until
        async def interrupt(deadline):
            if deadline == 3:
                raise InterruptedError
            await original(deadline)
        with patch.object(self,'until',interrupt), self.drop(False), self.assertRaises(InterruptedError):
            self.drive()
        partial = summarize(self.root)
        self.assertEqual(partial['executed'],3)
        self.assertIsNone(partial['recovery_consistent'])
        final = self.drive(True)
        self.assertEqual(final['executed'],8)
        self.assertEqual(final['markets']['perp']['actual'],6)
        self.assertEqual(final['markets']['perp']['missed_by_reason']['report_gap'],2)
        self.assertTrue(final['recovery_consistent'])

    def test_damage(self):
        init = Host.__init__
        def damaged(host,*args,**kw):
            init(host,*args,**kw)
            if host.portfolio.account.decision_time >= 0:
                host.portfolio.account.cash += 1
        with patch.object(Host,'__init__',damaged), self.assertRaisesRegex(ValueError,'recovery mismatch'):
            self.drive()
        self.assertFalse(summarize(self.root)['recovery_consistent'])
        with self.assertRaisesRegex(ValueError,'discrepancy'):
            self.drive(True)

    def test_replay_and_control(self):
        self.root.mkdir()
        for asset in ('stock','perp'):
            calls = []
            def decide(a,t,f,s,c):
                calls.append(t)
                return {'A':dict(symbol='X',quantity=2,expires_at=t+60)},s
            with Host(self.root,asset,{'A':(1,decide)}) as h:
                p = h.portfolio
                def one(t,feed=True):
                    def quote(a,stamp):
                        if not feed:
                            raise ConnectionError
                        return {'X':dict(price=100 if a=='stock' else 100000,volume=10,tradable=True)}
                    return asyncio.run(dispatch({asset:h},start=t,slots=1,interval=60,due={asset:[t]},
                                                quotes=quote,clock=lambda:self.now,until=self.until))['events'][0]
                facts = p.venue.facts
                with patch.object(p.venue,'facts',lambda n:(e for e in facts(n) if e['kind']!='accept')):
                    event = one(60)
                    self.assertEqual(event['markets'][asset],'decided')
                    self.assertEqual(event['report_gaps'],[asset])
                    self.assertEqual(one(60,False)['markets'][asset],'already_committed')
                self.assertEqual(one(60,False)['markets'][asset],'already_committed')
                self.assertEqual(p.account.pending['X-60']['status'],'LIVE')
                self.assertEqual(one(120,False)['markets'][asset],'feed_disconnected')
                with self.drop(False):
                    self.assertEqual(one(120)['markets'][asset],'report_gap')
                self.assertEqual(one(120)['markets'][asset],'decided')
                p.stop(120)
                self.assertEqual(one(120)['markets'][asset],'already_committed')
                self.assertEqual(one(180)['markets'][asset],'stopped')
                p.halt(180)
                self.assertEqual(one(240)['markets'][asset],'halted')
                self.assertEqual(calls,[60,120])
