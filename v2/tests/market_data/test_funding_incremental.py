import json
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import parse_qs,urlsplit
from usdm_funding import collect_funding, updates


class Incremental(unittest.TestCase):
    def collect(self,root,cutoff,events,overlap_ms=None,start=0,disconnect=False,asset='SYN'):
        self.calls=[]
        def send(method,url):
            q=parse_qs(urlsplit(url).query)
            a,b=int(q['startTime'][0]),int(q['endTime'][0])+1
            self.calls.append((a,b))
            if disconnect and len(self.calls)==2:
                raise ConnectionError()
            rows=[dict(symbol=asset,fundingTime=t,fundingRate='-0.01') for t in events if a<=t<b]
            return 200,json.dumps(rows[:2]).encode()
        result=collect_funding(root,asset=asset,start=start,end=200,cutoff=cutoff,transport=send,
                               clock=lambda:300,limit=2,overlap_ms=overlap_ms)
        self.assertEqual(result['pages'],len(self.calls))
        return result['version']

    def times(self,root,v):
        rows=updates.published(root,'usdm',v,['SYN'],['1970-01'])['facts']
        self.assertTrue(all(r['available_at'] is None for r in rows))
        return sorted(r['time'] for r in rows if r['field']=='funding_rate')

    def test_boundary(self):
        for width in (29,28):
            with TemporaryDirectory() as root:
                old=self.collect(root,100,[],width)
                events=[71,100,123,149,150]
                current=self.collect(root,150,events,width)
                self.assertEqual(self.calls[0],(100-width,150))
                self.assertEqual(self.times(root,current),events[0 if width==29 else 1:-1])
                self.assertEqual(self.times(root,old),[])
                self.assertEqual(self.calls,[(a,150) for a in ([71,100,123,149] if width==29 else [72,123,149])])
                repaired=self.collect(root,100,events)
                self.assertEqual(self.times(root,repaired),events[:-1])
                updates.verify_responses(root,'usdm',repaired)

    def test_unchanged_cutoff(self):
        with TemporaryDirectory() as root:
            self.collect(root,100,[],29)
            self.collect(root,100,[],29)
            self.assertEqual(self.calls,[(71,100)])
            v=self.collect(root,100,[71],29)
            self.assertEqual(self.calls,[(71,100),(72,100)])
            self.assertEqual(self.times(root,v),[71])
            self.assertEqual(self.collect(root,100,[71],29),v)
            self.assertIsNotNone(self.collect(root,100,[],29,asset='ALT'))
            self.assertEqual(self.calls,[(0,100)])

    def test_restart_and_hole(self):
        with TemporaryDirectory() as root:
            self.collect(root,20,[])
            self.collect(root,80,[],start=50)
            v=self.collect(root,100,[33,90],1)
            self.assertEqual(self.calls,[(19,50),(34,50),(79,100),(91,100)])
            self.assertEqual(self.times(root,v),[33,90])
        with TemporaryDirectory() as root:
            with self.assertRaises(ConnectionError):
                self.collect(root,100,[10,39,75],1,disconnect=True)
            v=self.collect(root,100,[10,39,75],1)
            self.assertEqual(self.calls,[(39,100),(75,100),(76,100)])
            self.assertEqual(self.times(root,v),[10,39,75])

    def test_empty_and_invalid(self):
        with TemporaryDirectory() as root:
            self.assertIsNone(self.collect(root,0,[],1))
            self.assertFalse(self.calls)
            for width in [True,False,0,-1,1.0]:
                with self.assertRaises(ValueError):
                    self.collect(root,100,[],width)
