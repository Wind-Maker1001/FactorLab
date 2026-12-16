import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import parse_qs,urlsplit

from market_round import run_round
from test_vision_backfill import daily, ASSET, DAY
from fl2 import updates

H=updates.HOUR
B=dict(stream='bars_1h',asset='BARUSDT',start=0,end=2*H,onboard=0,overlap=False)
F=dict(stream='funding',asset='RATEUSDT',start=0,end=100,overlap_ms=1)
O=dict(stream='open_interest',asset=ASSET,start='1970-01-01',end='1970-01-03',overlap=False)


def bar(t):
    return 200,json.dumps([[t,'1','2','1','2','1',t+H-1,'2',1,'1','2','0']]).encode()


def funding(*ts):
    return 200,json.dumps([dict(symbol=F['asset'],fundingTime=t,fundingRate='0.01') for t in ts]).encode()


class Round(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)

    def collect(self,tasks,*responses):
        seq=iter(responses)
        self.calls=[]
        def send(method,url):
            p=urlsplit(url)
            q=parse_qs(p.query)
            self.calls.append((q['symbol'][0],int(q['startTime'][0])) if q else (ASSET,p.path[-14:-4]))
            item=next(seq)
            if isinstance(item,Exception):
                raise item
            return item
        r=run_round(self.root,tasks=tasks,cutoff=2*DAY,transport=send,clock=lambda:3*DAY)
        self.assertEqual(r['requests'],len(responses))
        self.assertEqual(sum(o['requests'] for o in r['outcomes']),len(responses))
        return r

    def test_mixed_restarts(self):
        tasks=[B,F,O,B|dict(asset='TAILUSDT')]
        first=self.collect(tasks,bar(0),bar(H),funding(37),(429,b'[]'))
        self.assertEqual(first['unattempted'],tasks[2:])
        self.assertEqual(first['outcomes'][-1]['status'],'rate_limited')
        old=updates._manifest(self.root,'usdm',first['version'])
        self.assertEqual(old['coverage'],{'BARUSDT/bars_1h':[[0,2*H]],'RATEUSDT/funding':[[0,38]]})
        second=self.collect(tasks,funding(37,99),(200,daily('1970-01-01')),(418,b'not a ZIP'))
        self.assertEqual(self.calls,[('RATEUSDT',37),(ASSET,'1970-01-01'),(ASSET,'1970-01-02')])
        self.assertEqual(second['unattempted'],tasks[3:])
        self.assertEqual(second['outcomes'][-1]['http_status'],418)
        self.assertEqual(updates._manifest(self.root,'usdm',second['version'])['coverage'][ASSET+'/open_interest'],[[0,DAY]])
        third=self.collect(tasks,funding(99),(200,daily('1970-01-02')),bar(0),bar(H))
        self.assertEqual(self.calls,[('RATEUSDT',99),(ASSET,'1970-01-02'),('TAILUSDT',0),('TAILUSDT',H)])
        self.assertFalse(third['unattempted'])
        self.assertEqual([o['requests'] for o in third['outcomes']],[0,1,1,2])
        self.assertEqual(updates._manifest(self.root,'usdm',first['version']),old)
        self.assertEqual(len(updates.verify_responses(self.root,'usdm',third['version'])),9)
        fourth=self.collect(tasks,funding(99))
        self.assertEqual(fourth['version'],third['version'])

    def test_bar_limit_and_disconnect(self):
        tasks=[B,O,F]
        r=self.collect(tasks,bar(0),(429,b''))
        self.assertEqual(r['unattempted'],[O,F])
        self.assertEqual(r['outcomes'][0]['http_status'],429)
        r=self.collect(tasks,bar(H),ConnectionError(),funding(99))
        self.assertEqual(self.calls,[('BARUSDT',H),(ASSET,'1970-01-01'),('RATEUSDT',0)])
        self.assertEqual([o['status'] for o in r['outcomes']],['complete','interrupted','incremental_pass'])

    def test_first_request_limited_and_missing(self):
        r=self.collect([F,O,B],(418,b''))
        self.assertIsNone(r['version'])
        self.assertEqual(r['unattempted'],[O,B])
        r=self.collect([O,F],(404,b''),(404,b''),funding())
        self.assertEqual([o['status'] for o in r['outcomes']],['pending','incremental_pass'])
