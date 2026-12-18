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

    def test_vision_receipt_audit(self):
        from vision_backfill import audit_receipts
        t = 3*DAY
        clocks = iter([t,t+10,t+50,t+60])
        responses = iter([(200,daily(O['start'])),(404,b''),(200,daily('1970-01-02')),(404,b'')])
        def collect(task):
            return run_round(self.root,root_id='local',tasks=[task],cutoff=2*DAY,
                             transport=lambda *_:next(responses),clock=lambda:next(clocks))
        old,new = collect(O),collect(O)
        refresh = collect(dict(O,overlap=True))
        def audit(pin,offset,reports=(refresh,new,old,old)):
            return audit_receipts(self.root,pin['version'],root_id='local',asset=ASSET,day='1970-01-02',
                                  cutoff=t+offset,reports=reports)
        self.assertEqual(audit(old,60)['missing_archive_at'],[t+10])
        self.assertEqual(audit(old,60)['pages'],[])
        self.assertEqual(audit(old,60,())['status'],'no_evidence')
        self.assertEqual(audit(new,60,(refresh,))['status'],'received')
        for off,status in [(9,'no_evidence'),(10,'missing_archive'),(49,'missing_archive'),
                           (50,'backfilled'),(60,'backfilled')]:
            result = audit(new,off)
            self.assertEqual(result['status'],status)
            self.assertEqual(len(result['pages']),int(off>=50))
        self.assertEqual(result['pages'][0]['raw_sha256'],new['outcomes'][0]['days'][0]['raw_sha256'])

    def test_catalog_receipt_ownership(self):
        from shutil import copytree
        from usdm_collect import SupplyCatalog
        task = dict(O,end='1970-01-02')
        def run(path,identity,job,response,t):
            return run_round(path,root_id=identity,tasks=[job],cutoff=DAY,
                             transport=lambda *_:response,clock=lambda:t)
        local = self.root/'local'
        absent = run(local,'local',task,(404,b''),2*DAY)
        empty = run(self.root/'empty','empty',task,(404,b''),2*DAY)
        parent = run(local,'local',dict(B,end=H),bar(0),3*DAY)
        other = copytree(local,self.root/'other')
        foreign = run(other,'other',task,(404,b''),4*DAY)
        legacy = run(local,None,task,(404,b''),4*DAY)
        success = run(local,'local',task,(200,daily(task['start'])),5*DAY)
        moved = local.rename(self.root/'moved')
        for pin,before,after in [(parent,'no_evidence','missing_archive'),
                                 (success,'received','backfilled')]:
            catalog = SupplyCatalog()
            catalog.register('local',moved,version=pin['version'])
            def audit(reports):
                return catalog.audit_receipts('local',asset=ASSET,day=task['start'],
                                              cutoff=5*DAY,reports=reports)
            reports = [foreign,empty,legacy,success]
            self.assertEqual(audit(reports)['status'],before)
            result = audit([absent]+reports)
            self.assertEqual(result['status'],after)
            self.assertEqual(result['missing_archive_at'],[2*DAY])

    def test_retained_rounds(self):
        from market_round import retained_rounds
        from usdm_collect import SupplyCatalog
        task = dict(O,end='1970-01-04')
        def run(send,t):
            return run_round(self.root,root_id='local',tasks=[task],cutoff=3*DAY,
                             transport=send,clock=lambda:t)
        def first(_,url):
            day = url[-14:-4]
            if day=='1970-01-03':
                raise ConnectionError()
            return (404,b'') if day=='1970-01-02' else (200,daily(day))
        old = run(first,4*DAY)
        self.assertEqual(old['outcomes'][0]['status'],'interrupted')
        new = run(lambda _,url:(200,daily(url[-14:-4])),5*DAY)
        moved = self.root/'moved'
        moved.mkdir()
        for child in list(self.root.iterdir()):
            if child!=moved:
                child.rename(moved/child.name)
        self.assertCountEqual(retained_rounds(moved),[old,new])
        for report,status,without in [(old,'missing_archive','no_evidence'),(new,'backfilled','received')]:
            catalog = SupplyCatalog()
            catalog.register('local',moved,version=report['version'])
            def audit(**kw):
                return catalog.audit_receipts('local',asset=ASSET,day='1970-01-02',cutoff=5*DAY,**kw)['status']
            self.assertEqual(audit(),status)
            self.assertEqual(audit(reports=[]),without)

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

    def test_vision_prefix_receipts(self):
        first = self.collect([O],(404,b''),ConnectionError())['outcomes'][0]
        self.assertEqual(first['days'],[dict(day='1970-01-01',status='missing_archive',received_at=3*DAY)])
        stopped = self.collect([O],(200,daily('1970-01-01')),(429,b''))['outcomes'][0]
        page, = stopped['days']
        self.assertEqual((page['day'],page['status'],page['version']),('1970-01-01','complete',stopped['version']))
        resumed = self.collect([O],(200,daily('1970-01-02')))
        self.assertEqual(self.calls,[(ASSET,'1970-01-02')])
        old, = updates.verify_responses(self.root,'usdm',page['version'])
        self.assertEqual(page['raw_sha256'],old['pages'][0]['binding']['raw_sha256'])
        self.assertEqual(resumed['outcomes'][0]['status'],'complete')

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
