import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import UUID
import json
from unittest import TestCase
from copy import deepcopy

from fl2.host import Host
from unknown_execution import compare_unknown

class Bridge(TestCase):
    def test_stock(self):
        exercise('stock')

    def test_perp(self):
        exercise('perp')


def exercise(asset):
    stock=asset=='stock';oid='X-60';remote=str(UUID(int=101)) if stock else 1
    scope=dict(venue='alpaca' if stock else 'usdm',environment='demo',account='A',oid=oid,symbol='X')
    issue=dict(scope,sent_ns=60000000000,qty=2,lot_size='1' if stock else '.001',limit='100' if stock else '100000',reduce_only=False,tif='GTC')
    def snap(n):
        if stock:return dict(account='A',client_order_id=oid,symbol='X',id=remote,side='buy',qty='2',filled_qty=str(n),type='limit',time_in_force='gtc',limit_price='100',updated_at=f'1970-01-01T00:0{n+1}:00Z',submitted_at='1970-01-01T00:01:00Z',status='partially_filled' if n==1 else 'filled',filled_avg_price='100')
        return dict(account='A',clientOrderId=oid,symbol='X',orderId=remote,side='BUY',origQty='.002',executedQty=f'.00{n}',type='LIMIT',price='100000',timeInForce='GTC',time=60000,updateTime=(n+1)*60000,positionSide='BOTH',reduceOnly=False,status='PARTIALLY_FILLED' if n==1 else 'FILLED',cumQuote=str(n*100))
    def fill(n):
        if stock:return dict(account='A',id=str(UUID(int=101+n)),order_id=remote,symbol='X',activity_type='FILL',side='buy',qty='1',price='100',transaction_time=(60+n*60)*1000)
        return dict(account='A',id=n,orderId=remote,symbol='X',side='BUY',positionSide='BOTH',qty='.001',price='100000',time=(60+n*60)*1000,quoteQty='100',commission='.05',commissionAsset='USDT')
    def decide(*args):return {'A':dict(symbol='X',quantity=2,expires_at=120)},{}
    ticks={'X':dict(price=100 if stock else 100000,volume=1,tradable=True)}
    with TemporaryDirectory() as root,patch('fl2.alpaca.uuid4',side_effect=[UUID(int=i) for i in (101,102,103)]):
        def host():return Host(root,asset,{'A':(1,decide)})
        with host() as h:
            p=h.portfolio;send=p.venue.send
            def lost(*args):send(*args);raise ConnectionError
            with patch.object(p.venue,'send',lost):
                try:h.tick(60,ticks)
                except ConnectionError:pass
            p.venue.trade(120,ticks);p.checkpoint()
        with host() as h:
            p=h.portfolio;o=p.account.pending[oid];assert o['status']=='UNKNOWN'
            query=dict(scope,observed_ns=121000000000,outcome='found',row=snap(1))
            intent=deepcopy(o)
            f,g=fill(1),fill(2)
            def check(expected, rows, *, refresh=None, page_scope=scope, local_scope=scope,
                      foreign=None, q=query, limit=100, second=None, mapping='candidate_only'):
                def state():return p.dump(),p.db.total_changes,p.venue.db.total_changes
                before=state()
                events=[json.loads(b) for b, in p.db.execute('select body from events order by seq')]
                if foreign=='event':events[0]['environment']='other'
                if foreign=='order':next(e for e in events if e['kind']=='decision')['orders'][oid]['account']='B'
                journal=dict(local_scope,events=events,time_unit='s',fid_source='alpaca_activity_id')
                calls=[]
                def history(*args,**kwargs):
                    calls.append(kwargs)
                    if len(calls)>1:return second
                    return dict(page_scope,rows=rows)
                result=compare_unknown(asset,oid,intent,q,history,journal,issuance=issue,
                                       trade_time_unit='ms',snapshot=refresh,limit=limit)
                assert result['mapping']['status']==mapping,result
                assert (result['venue']['matched'],result['local']['matched'])==expected,result
                if second is not None:assert len(calls)==2
                assert state()==before
            fail=(False,False);partial=(True,False);ok=(True,True)
            check(fail,[f],q=dict(query,account='B'),mapping='account_conflict')
            check(fail,[f],q=dict(query,environment=None),mapping='unverified_scope')
            check(partial,[f,f]);assert o['status']=='UNKNOWN'
            with patch.object(p.venue,'send',side_effect=AssertionError):assert p.resume(121)
            check(ok,[f,f])
            for key,value in [('account','B'),('environment','live'),('venue','other')]:
                conflict={key:value}
                check(fail,[dict(f,**conflict)])
                check(fail,[f],refresh=dict(query,row=dict(snap(1),**conflict)))
                check(fail,[f],refresh=dict(query,**conflict))
                check(fail,[f],page_scope=dict(scope,**conflict))
                check(partial,[f],local_scope=dict(scope,**conflict))
                check(fail,[f],limit=1,second=dict(scope,rows=[],**conflict))
            check(fail,[f],page_scope={});check(partial,[f],local_scope={})
            check(fail,[f],refresh=dict(query,account=None))
            check(partial,[f],foreign='event');check(partial,[f],foreign='order')
            check(fail,[f,dict(f,**{'transaction_time' if stock else 'time':120001})])
            p.venue.trade(180,ticks)
            check(fail,[f,g]);check(ok,[f])
            fresh=dict(query,row=snap(2),observed_ns=181000000000)
            check(fail,[f,g],refresh=dict(fresh,row=dict(snap(2),**{'id' if stock else 'orderId':'other' if stock else 2})))
            check(partial,[f,g],refresh=fresh)
            assert p.reconcile(181);p.checkpoint()
        with host() as h:
            p=h.portfolio
            check(ok,[f,g,g],refresh=fresh)
            check(ok,[f,f],refresh=fresh,limit=2,second=dict(scope,rows=[g]))
            check(fail,[f,f],refresh=fresh,limit=2,second=dict(scope,rows=[dict(g,account='B')]))
            check(partial,[f])
            assert not p.account.pending and p.account.position('X')==2
