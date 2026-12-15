import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from tempfile import TemporaryDirectory
from decimal import Decimal as D
from unittest.mock import patch
import json
from fl2.host import Host
from funding_compare import compare_pages
from unittest import TestCase
from copy import deepcopy
calls=[]
def strategy(k):
    def choose(m,t,*args):
        calls.append((k,t));return {k:dict(symbol='X',quantity=0 if k=='B' and t>=240 else 2,expires_at=t+60)},{}
    return choose
def host(path):return Host(path,'perp',{k:(1,strategy(k)) for k in 'AB'})
def tick(n,f=0):return {'X':dict(price=100000,volume=n,tradable=True,funding=f)}
def order(n,client,side,q):
    known=dict(account='demo',symbol='X',orderId=n,clientOrderId=client,side=side,origQty=f'.00{q}')
    return known,dict(known,executedQty=f'.00{q}',positionSide='BOTH',status='FILLED',cumQuote=str(q*100)),lambda *a,**kw:trades
trades=[dict(account='demo',symbol='X',id=i,orderId=o,side=side,qty=f'.00{q}',quoteQty=str(100*q),price='100000',time=t*1000,commission=str(D('.05')*q),commissionAsset='USDT',positionSide='BOTH') for i,o,side,q,t in [(1,1,'BUY',1,120),(2,1,'BUY',3,180),(3,2,'SELL',2,300)]]
orders=[order(1,'X-60','BUY',4),order(2,'X-240','SELL',2)]

from unittest import TestCase
class Coverage(TestCase):
    def test_window(self):
        with TemporaryDirectory() as path:
            with host(path) as h:
                p=h.portfolio;v=p.venue;h.tick(60,tick(1));h.tick(120,tick(1));h.pause('A',121);h.tick(180,tick(3))
                held=[];report=v.report
                def delay(**e):
                    if e['kind']=='funding':held.append(e)
                    else:report(**e)
                with patch.object(v,'report',delay):v.trade(181,tick(0,'.00025'))
                v.trade(182,tick(0,'.00025'));h.tick(240,tick(1));p.checkpoint()
            with host(path) as h:
                p=h.portfolio;v=p.venue;h.tick(300,tick(2))
                def log():return [json.loads(b) for b, in p.db.execute('select body from events order by seq')]
                early=log()
                with v.db:v.report(**held[0])
                p.reconcile(310);events=log();before=p.dump(),p.db.total_changes,v.db.total_changes
                seq={e['time']:e['seq'] for e in events if e['kind']=='funding'}
                def fee(i,t):return dict(venue='usdm',environment='paper',account='demo',symbol='X',asset='USDT',incomeType='FUNDING_FEE',income='-.10',time=t*1000,tranId=i)
                a,b,c=fee(11,181),fee(12,182),fee(13,183)
                cov=dict(venue='usdm',environment='paper',account='demo',symbol='X',scope='FUNDING_FEE',complete=True,covered_from_ms=180000,covered_through_ms=301000,tran_ids=[11,12])
                x=dict(venue='usdm',environment='paper',account='demo',symbol='X',asset='USDT',time=181000,tranId=11,seq=14)
                y=dict(x,time=182000,tranId=12,seq=9)
                journal={k:v for k,v in cov.items() if k!='tran_ids'}
                journal['seqs']=[9,14]
                def run(pages,proof=(x,y),source=cov,local=journal,log=events,start=180000,end=301000,fill_end=None,env='paper'):
                    result=compare_pages('demo','X',log,orders,pages,coverage=source,journal_coverage=local,
                        venue='usdm',environment=env,fill_end_ms=fill_end,evidence=proof,start_ms=start,end_ms=end,complete_from_flat=True,
                        local_time_unit='s',trade_time_unit='ms')
                    self.assertEqual(before,(p.dump(),p.db.total_changes,v.db.total_changes))
                    return result
                k='funding:FUNDING_FEE:11';j='funding:FUNDING_FEE:12'
                full=run([[a],[b]])
                self.assertTrue(full['interval_complete']);self.assertFalse(full['interval_matched'])
                self.assertTrue(full['rows'][k]['account_matched']);self.assertFalse(full['rows'][k]['owners_matched'])
                self.assertEqual(run([[a],[a,b]]),full)
                for proof in [(dict(x,seq=9),dict(y,seq=14)),(dict(x,seq=9),y),(dict(x,time=182000),y)]:
                    out=run([[a,b]],proof);self.assertEqual(out['rows'][k]['link'],'conflict')
                    self.assertFalse(out['interval_complete'])
                self.assertEqual(run([[a,b]],())['rows'][j]['link'],'unverified')
                self.assertEqual(run([[dict(b,tranId=11)]])['rows'][k]['link'],'conflict')
                self.assertEqual(run([[a,b,c]])['rows']['funding:FUNDING_FEE:13']['link'],'conflict')
                for log in (events,early):
                    out=run([[b]],log=log);self.assertEqual(out['income_coverage']['missing'],['11'])
                    self.assertTrue(out['rows'][j]['owners_matched']);self.assertFalse(out['interval_complete'])
                self.assertEqual(run([[a,b]],log=early)['journal_coverage']['missing'],[14])
                self.assertEqual(run([])['unmatched_local'],[9,14])
                only=run([[b]],(y,),dict(cov,tran_ids=[12]),dict(journal,seqs=[9]),start=182000)
                self.assertTrue(only['interval_matched'])
                for src,loc in [(None,journal),(cov,None)]:
                    self.assertFalse(run([[a,b]],source=src,local=loc)['interval_complete'])
                empty=run([],(),dict(cov,tran_ids=[]),dict(journal,seqs=[]),start=183000)
                self.assertTrue(empty['interval_matched']);self.assertFalse(run([],(),None,None,start=183000)['interval_complete'])
                self.assertFalse(run([[dict(b,income='-.09')]],(y,),dict(cov,tran_ids=[12]),dict(journal,seqs=[9]),start=182000)['interval_matched'])
                for row in (dict(b,income='-.11'),fee(14,302)):
                    with self.assertRaises(ValueError):run([[a,b],[row]])
                for field, value in [('venue','other'),('environment','live'),('account','other'),('symbol','Y')]:
                    wrong={field:value}
                    for src,loc in [(dict(cov,**wrong),journal),(cov,dict(journal,**wrong))]:
                        out=run([],(),dict(src,tran_ids=[]),dict(loc,seqs=[]),start=183000)
                        self.assertEqual(out['scope'],'conflict');self.assertFalse(out['interval_complete'])
                    self.assertEqual(run([[a],[b,dict(b,**wrong)]])['scope'],'conflict')
                    self.assertEqual(run([[a,b]],(x,dict(y,**wrong)))['scope'],'conflict')
                    if field!='symbol':
                        tagged=deepcopy(events)
                        next(e for e in tagged if e['kind']=='funding').update(wrong)
                        self.assertEqual(run([[a,b]],log=tagged)['scope'],'conflict')
                        tagged=deepcopy(events)
                        next(e for e in tagged if e['kind']=='decision')['orders']['X-60'].update(wrong)
                        self.assertEqual(run([[a,b]],log=tagged)['scope'],'conflict')
                    def omit(record):return {k:v for k,v in record.items() if k!=field}
                    for result in (run([[omit(a),b]]),run([[a,b]],(omit(x),y)),
                                   run([],(),omit(cov),journal),run([],(),cov,omit(journal))):
                        self.assertEqual(result['scope'],'unverified')
                self.assertEqual(run([],env=None)['scope'],'unverified')
                args=([[b]],(y,),dict(cov,tran_ids=[12]),dict(journal,seqs=[9]))
                edge=run(*args,start=182000,end=182000)
                self.assertTrue(edge['interval_complete']);self.assertIsNone(edge['rows'][j]['owners_matched'])
                self.assertTrue(run(*args,start=182000,end=182000,fill_end=300000)['interval_matched'])
                self.assertFalse(run([[b]],(y,),dict(cov,tran_ids=[12],covered_from_ms=182001),
                                     dict(journal,seqs=[9]),start=182000)['interval_complete'])
                self.assertFalse(run([[b]],(y,),dict(cov,tran_ids=[12]),
                                     dict(journal,seqs=[9],covered_through_ms=300999),start=182000)['interval_complete'])
