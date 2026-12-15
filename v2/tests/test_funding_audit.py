from pathlib import Path
from runpy import run_path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fl2.portfolio import Portfolio

inspect_portfolio = run_path(str(Path(__file__).parents[1] / 'tools' / 'funding_audit.py'))['inspect_portfolio']


def tick(price=100000, rate=0):
    return {'X':dict(price=price, volume=10, tradable=True, funding=rate)}


class Funding(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.p = Portfolio(self.root,'perp')
        self.addCleanup(self.p.close)
        self.p.minute(60,tick(),{'X':{'A':3}})
        self.p.minute(120,tick(),{})

    def receive(self, transform, stamp=180):
        p = self.p
        # Reproduce legacy journal discrepancies after source verification.
        original = p._reports
        def changed(venue):
            for event in original(venue):
                yield transform(event)
        with patch.object(p,'_reports',changed):
            self.assertTrue(p.reconcile(stamp))

    def inspect(self,p):
        def state():
            return p.dump(), p.db.total_changes, p.venue.db.total_changes
        before = state()
        with patch.object(p.venue,'send') as send, patch.object(p,'resume') as resume:
            result = inspect_portfolio(p)
            send.assert_not_called()
            resume.assert_not_called()
        self.assertEqual(state(),before)
        return result

    def test_checkpoint_undercharge(self):
        p = self.p
        p.venue.trade(180,tick(110000,'.001'))
        self.receive(lambda e:dict(e,amount='0.03') if e['kind']=='funding' else e)
        p.minute(180,tick(110000),{'X':{'A':4}})
        p.checkpoint()
        before = p.dump()
        p.close()
        with Portfolio(self.root,'perp') as reopened:
            self.assertEqual(before,reopened.dump())
            self.assertTrue(reopened.resume(180))
            self.assertTrue(reopened.reconcile(180))
            self.assertEqual(reopened.account.position('X'),reopened.venue.position('X'))
            r = self.inspect(reopened)
            self.assertFalse(r['matched'])
            self.assertEqual((r['venue_amount'],r['local_amount'],r['delta']),('0.33','0.03','-0.30'))
            self.assertEqual([(e['seq'],e['kind']) for e in r['differences']],[(6,'conflict')])

    def test_offsetting(self):
        v = self.p.venue
        v.trade(180,tick(110000,'.001'))
        v.trade(240,tick(110000,'-.001'))
        def alter(e):
            if e['kind']=='funding':
                return dict(e,amount='.03' if e['time']==180 else '-.03')
            return e
        self.receive(alter,240)
        r = self.inspect(self.p)
        self.assertEqual((r['delta'],len(r['differences']),r['matched']),('0.00',2,False))

    def test_cut_and_clean(self):
        p = self.p
        self.assertFalse(self.inspect(p)['matched'])
        p.venue.trade(180,tick(110000,'.001'))
        self.assertIn('incomparable',self.inspect(p)['reason'])
        self.assertTrue(p.reconcile(200))
        self.assertTrue(self.inspect(p)['matched'])
        with p.venue.db:
            p.venue.report(kind='funding',symbol='X',time=180,amount='-0.12')
        r = self.inspect(p)
        self.assertEqual(r['local_time'],r['venue_time'])
        self.assertIn('incomparable',r['reason'])
        self.assertTrue(p.reconcile(210))
        self.assertEqual(self.inspect(p)['venue_amount'],'0.21')

    def test_missing_and_extra(self):
        self.p.venue.trade(180,tick(110000,'.001'))
        def alter(e):
            if e['kind']=='funding':
                return dict(kind='duplicate',seq=e['seq'])
            return dict(kind='funding',seq=e['seq'],symbol='X',amount='0.33',time=180)
        self.receive(alter)
        # A later intact mark aligns both clocks without restoring the replaced report.
        self.p.venue.trade(240,tick())
        self.p.reconcile(240)
        r = self.inspect(self.p)
        self.assertEqual([e['kind'] for e in r['differences']],['extra_local','missing_local'])
        self.assertEqual(r['delta'],'0.00')
        self.assertFalse(r['matched'])

    def test_time_and_symbol(self):
        self.p.minute(140,{'Y':tick()['X']},{'Y':{'B':1}})
        self.p.minute(160,{'Y':tick()['X']},{})
        self.p.venue.trade(180,tick(110000,'.001'))
        self.receive(lambda e:dict(e,time=179,symbol='Y') if e['kind']=='funding' else e)
        r = self.inspect(self.p)
        self.assertFalse(r['matched'])
        self.assertEqual(r['differences'][0]['local'],dict(symbol='Y',time=179,amount='0.33'))
