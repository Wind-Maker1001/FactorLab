import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from importlib.util import find_spec
from runpy import run_path

from fl2 import updates

collect = run_path(str(Path(__file__).parents[1] / 'tools' / 'usdm_collect.py'))['collect']
H = updates.HOUR


def response(*times):
    return json.dumps([dict(open_time=t,close_time=t+H-1,open='1',high='2',low='1',close='2',
                            volume='0',quote_volume='0') for t in times])


@unittest.skipUnless(find_spec('pyarrow'), 'requires PyArrow')
class Collector(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.calls = []

    def collect(self, *pages, **kw):
        replies = iter(pages)
        def fetch(asset,a,b):
            self.calls.append((a,b))
            item = next(replies)
            if item is None:
                raise ConnectionError('offline disconnect')
            return response(*item), kw.get('cutoff',5*H)
        return collect(self.root,fetch=fetch,**(dict(asset='SYN',start=0,end=5*H,cutoff=5*H,onboard=0)|kw))

    def test_restart_short_gap_and_overlap(self):
        with self.assertRaises(ConnectionError):
            self.collect([0,2*H],None)
        self.assertEqual(self.calls,[(0,5*H),(3*H,5*H)])
        self.calls.clear()
        result = self.collect([H],[3*H],[4*H])
        self.assertEqual(self.calls,[(H,2*H),(3*H,5*H),(4*H,5*H)])
        self.assertEqual(result['pending'],[])
        self.assertEqual(self.collect()['pages'],0)
        for _ in range(2):
            self.assertEqual(self.collect([4*H],overlap=True)['version'],result['version'])
        updates.verify_responses(self.root,'usdm',result['version'])
        rows = updates.published(self.root,'usdm',result['version'],['SYN'],['1970-01'])['facts']
        self.assertEqual(len(rows),35)
        self.assertTrue(all(r['available_at'] is None and 'disclosed_at' not in r for r in rows))

    def test_empty_then_backfill(self):
        r = self.collect([0],[])
        self.assertEqual(r['pages'],2)
        self.assertEqual(r['pending'],[[H,5*H]])
        self.assertEqual(self.collect([])['version'],r['version'])
        self.assertEqual(self.collect([H,3*H,4*H])['pending'],[[2*H,3*H]])
        self.assertEqual(self.collect([2*H])['pending'],[])

    def test_month_boundary(self):
        m = 31*24*H
        request = dict(start=m-2*H,end=m+2*H,cutoff=m+2*H)
        old = self.collect([m-2*H,m+H],**request)
        self.assertEqual(old['pending'],[[m-H,m+H]])
        new = self.collect([m-H,m],**request)
        self.assertEqual(new['pending'],[])
        self.assertEqual(self.calls[-1],(m-H,m+H))
        for r,count in [(old,2),(new,4)]:
            data = updates.published(self.root,'usdm',r['version'],['SYN'],['1970-01','1970-02'])
            self.assertEqual(sum(f['field']=='close' for f in data['facts']),count)

    def test_listing_and_in_progress(self):
        self.assertIsNone(self.collect(onboard=6*H)['window'])
        self.assertIsNone(self.collect(cutoff=H-1)['window'])
        self.collect([2*H,3*H],onboard=H+1,cutoff=5*H-1)
        self.assertEqual(self.calls,[(2*H,4*H)])
        with self.assertRaises(ValueError):
            self.collect([4*H],start=3*H,cutoff=5*H-1,overlap=True)
        with self.assertRaises(ValueError):
            collect(self.root,asset='SYN',start=4*H,end=5*H,cutoff=5*H,onboard=0,
                    fetch=lambda *_: (response(4*H),5*H-1))

    def test_explicit_overlap_new_tail(self):
        self.collect([0,H],end=2*H)
        r = self.collect([H,2*H,3*H,4*H],overlap=True)
        self.assertEqual(self.calls[-1],(H,5*H))
        self.assertEqual(r['pending'],[])
        data = updates.published(self.root,'usdm',r['version'],['SYN'],['1970-01'])
        self.assertEqual(len(data['facts']),35)

    def test_bounded_empty_windows(self):
        r = self.collect([],[],end=1501*H,cutoff=1501*H)
        self.assertEqual(self.calls,[(0,1500*H),(1500*H,1501*H)])
        self.assertEqual(r['pending'],[[0,1501*H]])
