from tempfile import TemporaryDirectory
import unittest
from test_market_round import run_round, B,F,O,H,DAY,bar,daily,funding


class Scope(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=tmp.name

    def collect(self,tasks,cutoff,*responses):
        seq=iter(responses)
        r=run_round(self.root,tasks=tasks,cutoff=cutoff,clock=lambda:3*DAY,transport=lambda *_:next(seq))
        self.assertEqual(r['requests'],len(responses))
        return r['outcomes']

    def test_none_eligible(self):
        results=self.collect([O,B|dict(onboard=3*DAY),F|dict(start=DAY,end=2*DAY)],DAY-1)
        for result in results:
            self.assertEqual(result['status'],'no_eligible_window')
            self.assertIsNone(result['window'])
            self.assertIsNone(result['version'])

    def test_empty_days_and_truncation(self):
        a,=self.collect([O],DAY+1,(200,daily('1970-01-01')))
        b,=self.collect([O],DAY+1)
        self.assertEqual(b['days'],[])
        for row in (a,b):
            self.assertEqual(row['status'],'complete_window')
            self.assertEqual(row['window'],['1970-01-01','1970-01-02'])
        c,=self.collect([O],2*DAY,(404,b''))
        self.assertEqual(c['status'],'pending')
        d,=self.collect([O],2*DAY,(200,daily('1970-01-02')))
        e,=self.collect([O],2*DAY)
        self.assertEqual(e['days'],[])
        self.assertEqual(d['status'],e['status'])
        self.assertEqual(e['status'],'complete')
        self.assertEqual(e['window'],[O['start'],O['end']])

    def test_hourly_clipping(self):
        a,=self.collect([B],H+1,bar(0))
        b,=self.collect([B|dict(onboard=1)],2*H,bar(H))
        self.assertEqual([a['window'],b['window']],[[0,H],[H,2*H]])
        self.assertEqual([a['status'],b['status']],['complete_window']*2)
        c,=self.collect([B],2*H)
        self.assertEqual(c['status'],'complete')

    def test_empty_market_response(self):
        f,=self.collect([F],55,funding())
        self.assertEqual((f['window'],f['status'],f['pages']),([0,55],'incremental_pass',1))
        f,=self.collect([F|dict(overlap_ms=None)],100,funding())
        self.assertEqual((f['window'],f['status']),([0,100],'reconciled_range'))
        b,=self.collect([B],H,funding())
        self.assertEqual((b['status'],b['pending']),('pending',[[0,H]]))
