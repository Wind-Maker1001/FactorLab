import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from tempfile import TemporaryDirectory
from decimal import Decimal as D
from unittest.mock import patch
import json
from fl2.host import Host
from funding_compare import compare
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

class FundingCompare(TestCase):
    def test_postings(self):
        for stamp in (180,181):
            for late in (False,True):
                for cents in (10,-10,1,-1):
                    with self.subTest(stamp=stamp,late=late,cents=cents), TemporaryDirectory() as path:
                        self.exercise(path,stamp,late,cents)

    def exercise(self,path,stamp,late,cents):
        calls.clear()
        with host(path) as h:
            p=h.portfolio;v=p.venue;h.tick(60,tick(1));h.tick(120,tick(1));h.pause('A',121)
            report=v.report;held=[]
            def delay(**e):
                if late and e['kind']=='funding':held.append(e)
                else:report(**e)
            with patch.object(v,'report',delay):
                h.tick(180,tick(3,cents/10000 if stamp==180 else 0))
                if stamp==181:
                    v.trade(181,tick(0,cents/40000));p.reconcile(181)
            h.tick(240,tick(1));p.checkpoint()
        with host(path) as h:
            p=h.portfolio;v=p.venue;h.tick(300,tick(2))
            if late:
                with v.db:v.report(**held[0])
                self.assertTrue(p.reconcile(301))
            self.assertTrue(p.account.state['A']['paused'])
            self.assertFalse(any(k=='A' and t>120 for k,t in calls))
            self.assertEqual(p.account.positions['X'],{'A':2,'B':0})
            events=[json.loads(b) for b, in p.db.execute('select body from events order by seq')]
            original=deepcopy(events);before=p.dump(),p.db.total_changes,v.db.total_changes
            seq,=[e['seq'] for e in events if e['kind']=='funding']
            amount=D(-cents)/100
            def check(rank=None,value=amount,link=True,verified=orders):
                payment=dict(id='fee',time=stamp*1000,amount=str(value),asset='USDT',symbol='X',account='demo',exchange_rank=rank)
                r=compare('demo','X',events,verified,[payment],links={'fee':seq} if link else {},start_ms=180000,end_ms=301000,local_time_unit='s',trade_time_unit='ms',complete_from_flat=True,trade_ranks={'X:2':2} if rank else {})
                self.assertTrue(r['ready'],r);self.assertEqual(r['unmatched_local'],[] if link else [seq])
                return r['rows']['fee']
            self.assertIsNone(check(link=False)['account_matched'])
            missing=check(verified=[])
            self.assertTrue(missing['account_matched']);self.assertIsNone(missing['owners_matched'])
            row=check();self.assertTrue(row['account_matched'],row)
            if stamp==180:
                self.assertIsNone(row['owners_matched']);self.assertEqual(row['reason'],'ambiguous simultaneous fill')
                self.assertTrue(check(1)['owners_matched']);row=check(3)
            self.assertEqual(row['owners_matched'],stamp==181 and not late and abs(cents)==10,row)
            a=amount if late or stamp==180 or abs(cents)==1 else amount/2
            self.assertEqual(D(row['owners']['A']['difference']),a-amount/2)
            self.assertEqual(D(row['owners']['B']['difference']),amount/2-a)
            fine=check(3,amount+D('0.000000001'))
            self.assertFalse(fine['account_matched']);self.assertFalse(fine['owners_matched'])
            self.assertEqual(D(fine['difference']),D('-0.000000001'))
            self.assertEqual(events,original);self.assertEqual(before,(p.dump(),p.db.total_changes,v.db.total_changes))
