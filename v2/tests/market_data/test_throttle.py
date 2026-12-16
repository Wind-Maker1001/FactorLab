from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from urllib.parse import urlsplit,parse_qs

from collect_round import collect_round
from usdm_http import PageError
from usdm_funding import collect_funding
from vision_backfill import backfill
from test_vision_backfill import ASSET, DAY, daily
from fl2 import updates

H=updates.HOUR
OTHER='ALTUSDT'


class Stop(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.calls=[]
        self.response=[]
        self.day=daily('1970-01-01')

    def send(self,method,url):
        parsed=urlsplit(url)
        self.calls.append(parsed)
        return next(self.response)

    def run_round(self,stream,*responses):
        self.response=iter(responses)
        self.calls.clear()
        opts=dict(root=self.root,cutoff=3*DAY,clock=lambda:4*DAY,transport=self.send)
        if stream=='bars_1h':
            return collect_round(**opts,assets={ASSET:0,OTHER:0},start=0,end=2*H)
        results=[]
        for asset in (ASSET,OTHER):
            if stream=='funding':
                results.append(collect_funding(**opts,asset=asset,start=0,end=100,overlap_ms=1))
            else:
                results.append(backfill(**opts,asset=asset,start='1970-01-01',end='1970-01-03'))
        return results

    def check_stop(self,stream,status,*responses):
        if stream=='bars_1h':
            result=self.run_round(stream,*responses)
            self.assertEqual(result['unattempted'],[OTHER])
            self.assertEqual(result['outcomes'][0]['status'],'rate_limited')
            self.assertEqual(result['outcomes'][0]['http_status'],status)
        else:
            with self.assertRaises(PageError) as error:
                self.run_round(stream,*responses)
            self.assertEqual(error.exception.status,status)
        self.assertEqual(len(self.calls),len(responses))
        self.assertTrue(all(OTHER not in u.geturl() for u in self.calls))

    def test_initial_rejection(self):
        for stream in ('bars_1h','funding','open_interest'):
            for status,body in [(418,b'{"code":-1003}'),(429,b'[]'),(429,b'<html>429</html>'),(418,b'')]:
                with self.subTest(stream=stream,status=status,body=body):
                    self.check_stop(stream,status,(status,body))
                    self.assertFalse((self.root/'current.json').exists())

    def test_mid_round_shared_root(self):
        first={'bars_1h':json.dumps([[0,'1','2','1','2','1',H-1,'2',1,'0','0','0']]).encode(),
               'funding':json.dumps([dict(symbol=ASSET,fundingTime=37,fundingRate='0.01')]).encode(),
               'open_interest':self.day}
        coverage={}
        pointer=self.root/'current.json'
        for stream,body in first.items():
            self.check_stop(stream,429,(200,body),(429,b'[]'))
            saved=pointer.read_bytes()
            receipt=json.loads(saved)['receipt']
            coverage[ASSET+'/'+stream]=[[0,{'bars_1h':H,'funding':38,'open_interest':DAY}[stream]]]
            self.assertEqual(receipt['coverage'],coverage)
            self.check_stop(stream,418,(418,b'not a ZIP'))
            self.assertEqual(pointer.read_bytes(),saved)
            if stream=='open_interest':
                self.assertTrue(self.calls[0].path.endswith('1970-01-02.zip'))
            else:
                self.assertEqual(parse_qs(self.calls[0].query)['startTime'],[str(H if stream=='bars_1h' else 37)])
        chain=updates.verify_responses(self.root,'usdm',receipt['version'])
        self.assertEqual(len(chain),3)
        self.assertTrue(all(e['pages'][0]['verified'] for e in chain))

    def test_real_empty_and_missing_contracts(self):
        for stream in ('bars_1h','funding'):
            with self.assertRaises(PageError) if stream=='funding' else self.subTest(stream=stream):
                result=self.run_round(stream,(404,b'[]'),(404,b'[]'))
                self.assertEqual([r['status'] for r in result['outcomes']],['http_error']*2)
            self.assertFalse((self.root/'current.json').exists())
        result=self.run_round('open_interest',*[(404,b'no archive')]*4)
        self.assertEqual([d['status'] for r in result for d in r['days']],['missing_archive']*4)
        self.assertFalse((self.root/'current.json').exists())
        result=self.run_round('funding',(200,b'[]'),(200,b'[]'))
        self.assertEqual(len(self.calls),2)
        data=updates._manifest(self.root,'usdm',result[-1]['version'])
        self.assertEqual(data['coverage'],{a+'/funding':[[0,100]] for a in (ASSET,OTHER)})
        self.assertFalse(data['parts'])
