import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from tempfile import TemporaryDirectory
from decimal import Decimal as D
from unittest.mock import patch
import json
from fl2.host import Host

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
from contextlib import closing,ExitStack
import sqlite3,simulation_backup as backup
import funding_window as window
from unittest import TestCase
def fee(i,t):return dict(venue='usdm',environment='paper',account='demo',symbol='X',asset='USDT',incomeType='FUNDING_FEE',income='-.10',time=t*1000,tranId=i)
a,b,c=fee(11,181),fee(12,182),fee(13,183)
cov=dict(venue='usdm',environment='paper',account='demo',symbol='X',scope='FUNDING_FEE',complete=True,covered_from_ms=180000,covered_through_ms=301000,tran_ids=[11,12])
x=dict(venue='usdm',environment='paper',account='demo',symbol='X',asset='USDT',time=181000,tranId=11,seq=14)
y=dict(x,time=182000,tranId=12,seq=9)
journal={k:v for k,v in cov.items() if k!='tran_ids'}
journal['seqs']=[9,14]

class Window(TestCase):
    def test_restored_writer(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);path=root/'source';path.mkdir();snap=root/'snapshot';dst=root/'restored'
            with Host(path,'stock',{k:(1,strategy(k)) for k in 'AB'}):pass
            with host(path) as h:
                p=h.portfolio;v=p.venue;h.tick(60,tick(1));h.tick(120,tick(1));h.pause('A',121);h.tick(180,tick(3))
                held=[];report=v.report
                def delay(**e):
                    if e['kind']=='funding':held.append(e)
                    else:report(**e)
                with patch.object(v,'report',delay):v.trade(181,tick(0,'.00025'))
                v.trade(182,tick(0,'.00025'));h.tick(240,tick(1));p.checkpoint()
            expected={a:dict(cash='10000',instances={k:dict(version=1,inputs={}) for k in 'AB'}) for a in ('stock','perp')}
            backup.backup_dual(path,snap);backup.restore_dual(snap,dst,expected)
            with host(dst) as h,ExitStack() as stack:
                p=h.portfolio;v=p.venue
                with Host(dst,'stock',{k:(1,strategy(k)) for k in 'AB'}) as stock:
                    with self.assertRaises(ValueError):window.capture(stock.portfolio)
                def audit(cut,source=cov):
                    return cut('demo','X',orders,[[a,b]],coverage=source,journal_coverage=journal,
                               venue='usdm',environment='paper',evidence=(x,y),start_ms=180000,
                               end_ms=301000,complete_from_flat=True,local_time_unit='s',trade_time_unit='ms')
                def state():return p.dump(),p.db.total_changes,v.db.total_changes
                before=state();original=window.capture(p);initial=audit(original)
                self.assertEqual(before,state())
                self.assertEqual(initial['local_cut'],dict(event_seq=20,remote_cursor=11,funding_seqs=[9]))
                self.assertFalse(initial['interval_complete'])
                reader=window._reader
                def interleave(stack,writer):
                    db=reader(stack,writer)
                    def advance(sql):
                        if sql.startswith('SELECT body FROM events'):
                            h.tick(300,tick(2));p.checkpoint()
                    db.set_trace_callback(advance)
                    return db
                with patch.object(window,'_reader',interleave):
                    concurrent=window.capture(p)
                self.assertEqual(p.account.positions['X'],{'A':2,'B':0})
                self.assertEqual(audit(concurrent),initial)
                middle=window.capture(p)
                with v.db:v.report(**held[0])
                p.reconcile(310)
                info=(dst/'perp-pool.sqlite').stat()
                proof=dict(venue='usdm',environment='paper',account='demo',
                           database=(info.st_dev,info.st_ino),event_seq=24,remote_cursor=14)
                latest=window.capture(p,attribution=proof)
                p.checkpoint();before=state()
                mid=audit(middle);end=audit(latest)
                self.assertEqual(mid['local_cut'],dict(event_seq=23,remote_cursor=13,funding_seqs=[9]))
                self.assertFalse(mid['interval_complete'])
                self.assertEqual(end['local_cut'],dict(event_seq=24,remote_cursor=14,funding_seqs=[9,14]))
                self.assertTrue(end['interval_complete']);self.assertFalse(end['interval_matched'])
                late=end['rows']['funding:FUNDING_FEE:11']
                self.assertTrue(late['account_matched']);self.assertFalse(late['owners_matched'])
                self.assertEqual(D(late['owners']['A']['difference']),D('-.05'))
                self.assertEqual(D(late['owners']['B']['difference']),D('.05'))
                self.assertFalse(audit(latest,None)['interval_complete'])
                self.assertEqual(audit(original),initial)
                self.assertEqual(audit(window.capture(p,attribution=proof)),end)
                def single(cut,acct='demo',env='paper'):
                    def scoped(row):return dict(row,account=acct,environment=env)
                    def history(*args,**kwargs):return list(map(scoped,trades))
                    bundle=[(scoped(k),scoped(s),history) for k,s,_ in orders]
                    return cut(acct,'X',bundle,[[scoped(b)]],coverage=scoped(dict(cov,tran_ids=[12])),
                               journal_coverage=scoped(dict(journal,seqs=[9])),venue='usdm',environment=env,
                               evidence=[scoped(y)],start_ms=182000,end_ms=301000,complete_from_flat=True,
                               local_time_unit='s',trade_time_unit='ms')
                self.assertTrue(single(latest)['interval_matched'])
                for acct,env in [('other','paper'),('demo','live')]:
                    changed=single(latest,acct,env)
                    self.assertEqual(changed['scope'],'conflict');self.assertFalse(changed['interval_matched'])
                for missing in [None,dict(simulation_id=p.account.simulation_id),cov,dict(proof,account=None)]:
                    result=single(window.capture(p,attribution=missing))
                    self.assertEqual(result['scope'],'unverified');self.assertFalse(result['interval_complete'])
                    self.assertFalse(result['interval_matched']);self.assertEqual(result['local_cut'],end['local_cut'])
                    row=result['rows']['funding:FUNDING_FEE:12']
                    self.assertTrue(row['account_matched']);self.assertIsNone(row['owners_matched'])
                self.assertEqual(end['capture_attribution'],'verified')
                self.assertEqual(single(latest,'other')['capture_attribution'],'conflict')
                missing=window.capture(p)
                def inspect(**changes):
                    opts=dict(coverage=cov,journal_coverage=journal,venue='usdm',environment='paper',
                              evidence=(x,y),start_ms=180000,end_ms=301000,complete_from_flat=True,
                              local_time_unit='s',trade_time_unit='ms')
                    pages=changes.pop('pages',[[a,b]])
                    opts.update(changes)
                    result=missing('demo','X',orders,pages,**opts)
                    self.assertEqual(result['capture_attribution'],'unverified')
                    self.assertFalse(result['interval_complete'] or result['interval_matched'])
                    for item in result['rows'].values():
                        self.assertIsNone(item['owners_matched'])
                        self.assertNotEqual(item['link'],'verified')
                    return result
                for args,reason in [({'complete_from_flat':False},'unverified inventory scope'),
                                    ({'environment':None},'missing expected scope'),
                                    ({'coverage':None},'missing scope: income coverage'),
                                    ({'journal_coverage':None},'missing scope: journal coverage'),
                                    ({'coverage':dict(cov,environment='live')},'foreign income coverage environment')]:
                    self.assertEqual(inspect(**args)['reason'],reason)
                empty=inspect(pages=[],evidence=(),start_ms=183000,coverage=dict(cov,tran_ids=[]),
                              journal_coverage=dict(journal,seqs=[]))
                self.assertEqual(empty['reason'],'unverified local attribution')
                self.assertEqual(empty['rows'],{})
                key='funding:FUNDING_FEE:12'
                conflict=inspect(evidence=(x,dict(y,seq=x['seq'])))['rows'][key]
                self.assertEqual(conflict['reason'],'contradictory payment link')
                self.assertEqual(conflict['link'],'conflict')
                row=inspect(pages=[[a,dict(b,income='-.11')]])['rows'][key]
                self.assertFalse(row['account_matched']);self.assertEqual(D(row['difference']),D('.01'))
                proof['account']='other'
                self.assertTrue(single(latest)['interval_matched'])
                proof['account']='demo'
                with self.assertRaisesRegex(ValueError,'cut conflict'):
                    window.capture(p,attribution=dict(proof,event_seq=23,remote_cursor=13))
                self.assertEqual(before,state())
                twin=root/'twin'
                backup.restore_dual(snap,twin,expected)
                with host(twin) as peer:
                    peer.tick(300,tick(2));other=peer.portfolio
                    with other.venue.db:other.venue.report(**held[0])
                    other.reconcile(310)
                    self.assertEqual(single(window.capture(other))['local_cut'],end['local_cut'])
                    with self.assertRaisesRegex(ValueError,'cut conflict'):
                        window.capture(other,attribution=proof)
                h.pause('B',311)
                self.assertEqual(p.account.remote_cursor,14)
                with self.assertRaisesRegex(ValueError,'cut conflict'):
                    window.capture(p,attribution=proof)
                self.assertTrue(single(latest)['interval_matched'])
