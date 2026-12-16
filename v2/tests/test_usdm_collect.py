import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from importlib.util import find_spec
from runpy import run_path

from fl2 import updates

collector = run_path(str(Path(__file__).parents[1] / 'tools' / 'usdm_collect.py'))
collect = collector['collect']
plan_supply = collector['plan_supply']
replay_supply = collector['replay_supply']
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

    def test_empty_supply_origin(self):
        first = self.collect([0],end=H)['version']
        request = dict(asset='SYN',start=H,end=2*H)
        plan = plan_supply(self.root,version=first,**request)
        page = dict(request,response='[]',received_at=2*H,source='usdm',stream='bars_1h')
        def replay(**tags):
            return replay_supply(self.root,plan,plan_id=plan['plan_id'],pages=[page | tags])
        for tags in [dict(source='binance.usdm.forceOrders'),dict(stream='forceOrders')]:
            with self.subTest(**tags), self.assertRaisesRegex(ValueError,'page outside supply plan'):
                replay(**tags)
        version = replay()['version']
        updates.verify_responses(self.root,'usdm',version)
        self.assertEqual(plan_supply(self.root,version=version,**request)['actions'],
                         [dict(start=H,end=2*H,reason='requested_missing')])

    def test_reviewed_supply(self):
        first = self.collect([0,2*H],end=3*H)['version']
        request = dict(asset='SYN',start=0,end=5*H)
        plan = plan_supply(self.root,version=first,**request)
        self.assertEqual(plan['actions'],[dict(start=H,end=2*H,reason='requested_missing'),
                                          dict(start=3*H,end=5*H,reason='unrequested')])
        def page(a,b):
            return dict(asset='SYN',start=a,end=b,response=response(a),received_at=5*H)
        pages = [page(H,2*H),page(3*H,5*H),page(4*H,5*H)]
        def replay(data,review=plan):
            return replay_supply(self.root,review,plan_id=plan['plan_id'],pages=data)
        with self.assertRaisesRegex(ValueError,'different supply plan'):
            replay(pages,dict(plan,actions=plan['actions'][1:]))
        for bad in [pages[:-1],pages[::-1],pages+[pages[0]],[dict(pages[0],asset='OTHER'),*pages[1:]]]:
            with self.assertRaisesRegex(ValueError,'supply'):
                replay(bad)
        result = replay(pages)
        self.assertEqual(replay(pages),result)
        self.assertEqual(result['pages'],3)
        version = result['version']
        updates.verify_responses(self.root,'usdm',version)
        self.assertEqual(plan_supply(self.root,version=first,**request),plan)
        done = plan_supply(self.root,version=version,**request)
        self.assertEqual(done['actions'],[])
        self.assertEqual(replay_supply(self.root,done,plan_id=done['plan_id'],pages=[])['version'],version)
        with self.assertRaisesRegex(ValueError,'different supply plan'):
            replay([],done)
        with self.assertRaisesRegex(ValueError,'stale parent'):
            replay([dict(pages[0],response='[]'),*pages[1:]])
        for edition,n in [(first,2),(version,5)]:
            facts = updates.published(self.root,'usdm',edition,['SYN'],['1970-01'])['facts']
            self.assertEqual(sum(f['field']=='close' for f in facts),n)

    def test_catalog_supply(self):
        first = self.collect([0],end=H)['version']
        other = self.root/'other'
        second = collect(other,asset='SYN',start=0,end=2*H,cutoff=2*H,onboard=0,
                         fetch=lambda *_:(response(0,H),2*H))['version']
        catalog = collector['SupplyCatalog']()
        catalog.register('left',self.root,version=first)
        catalog.register('right',other,version=second)
        catalog.register('offline',self.root/'absent',version=first)
        with self.assertRaises(ValueError):
            catalog.register('left',other,version=second)
        view = catalog.query(asset='SYN',stream='bars_1h')
        left,right = view['assets']
        self.assertEqual([r['root_id'] for r in view['unavailable']],['offline'])
        self.assertFalse((self.root/'absent').exists())
        self.assertEqual(catalog.query(asset='OTHER')['assets'],[])
        self.assertEqual(left['accessibility'],'NOT_CHECKED')
        self.assertEqual(catalog.check_access(left),'READABLE')
        manifest = updates._manifest(other,'usdm',second)
        part, = manifest['parts'].values()
        payload = other/'objects'/(part['sha256']+'.parquet')
        payload.unlink()
        self.assertEqual(catalog.query(),view)
        self.assertEqual(catalog.check_access(right),'MISSING')
        self.assertEqual(catalog.supply(right,start=0,end=2*H)[1]['actions'],[])
        payload.write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError,'digest mismatch'):
            catalog.check_access(right)
        with self.assertRaisesRegex(ValueError,'different catalog edition'):
            catalog.supply(dict(left,root_id='right'),start=0,end=2*H)
        root,plan = catalog.supply(left,start=0,end=2*H)
        self.assertEqual(plan['actions'],[dict(start=H,end=2*H,reason='unrequested')])
        page = dict(asset='SYN',start=H,end=2*H,response=response(H),received_at=2*H)
        result = replay_supply(root,plan,plan_id=plan['plan_id'],pages=[page])
        self.assertEqual(catalog.query(),view)
        self.assertEqual(catalog.supply(left,start=0,end=2*H)[1],plan)
        facts = updates.published(root,'usdm',result['version'],['SYN'],['1970-01'])['facts']
        self.assertEqual(sum(f['field']=='close' for f in facts),2)

    def test_catalog_cli(self):
        import subprocess
        import sys
        from shutil import copytree

        first = self.collect([0],end=H)['version']
        folder = Path(self.enterContext(TemporaryDirectory()))
        copytree(self.root,folder/'copy')
        registrations = folder/'roots.json'
        registrations.write_text(json.dumps([dict(root_id='original',path=str(self.root),version=first),
                                             dict(root_id='copy',path='copy',version=first)]))
        tool = Path(__file__).resolve().parents[1]/'tools/usdm_collect.py'
        def cli(*args,fail=False):
            code = ('import runpy,sys;sys.path.insert(0,sys.argv.pop(1));sys.argv.pop(0);'
                    'runpy.run_path(sys.argv[0],run_name="__main__")')
            lib = Path(updates.__file__).parents[1]
            proc = subprocess.run([sys.executable,'-IB','-c',code,str(lib),str(tool),str(registrations),
                                   *map(str,args)],capture_output=True,text=True)
            if fail:
                self.assertIn('different registered root or edition',proc.stderr)
                self.assertNotEqual(proc.returncode,0)
            else:
                self.assertEqual(proc.returncode,0,proc.stderr)
                return json.loads(proc.stdout)
        view = cli('query','--asset','SYN','--check-access')
        self.assertEqual([row['accessibility'] for row in view['assets']],['READABLE']*2)
        review = cli('plan','copy','SYN',0,2*H)
        plan = folder/'plan.json'
        plan.write_text(json.dumps(review))
        pages = folder/'pages.json'
        pages.write_text(json.dumps([dict(asset='SYN',start=H,end=2*H,response=response(H),received_at=2*H)]))
        replay = (plan,review['plan']['plan_id'],pages)
        cli('replay','original',*replay,fail=True)
        result = cli('replay','copy',*replay)
        self.assertEqual(cli('replay','copy',*replay),result)
        self.assertNotEqual(result['version'],first)
        self.assertEqual(cli('receipt','copy')['version'],first)
        registrations.write_text(json.dumps([result]))
        receipt = cli('receipt','copy')
        self.assertEqual(receipt['version'],result['version'])
        self.assertEqual([page['verified'] for page in receipt['pages']],[True])
        cli('replay','copy',*replay,fail=True)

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
