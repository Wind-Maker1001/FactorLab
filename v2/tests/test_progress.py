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
        if stock:return dict(account='A',client_order_id=oid,symbol='X',id=remote,side='buy',qty='2',filled_qty=str(n),type='limit',time_in_force='gtc',limit_price='100',submitted_at='1970-01-01T00:01:00Z',status='partially_filled' if n==1 else 'filled',filled_avg_price='100')
        return dict(account='A',clientOrderId=oid,symbol='X',orderId=remote,side='BUY',origQty='.002',executedQty=f'.00{n}',type='LIMIT',price='100000',timeInForce='GTC',time=60000,positionSide='BOTH',reduceOnly=False,status='PARTIALLY_FILLED' if n==1 else 'FILLED',cumQuote=str(n*100))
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
            key='transaction_time' if stock else 'time'
            def run(name,rows,q=query,refresh=None,reverse=False):
                before=p.dump(),p.db.total_changes,p.venue.db.total_changes
                events=[json.loads(b) for b, in p.db.execute('select body from events order by seq')]
                if reverse:
                    i,j=[i for i,e in enumerate(events) if e['kind']=='fill'];events[i],events[j]=events[j],events[i]
                journal=dict(scope,events=events,time_unit='s',fid_source='alpaca_activity_id')
                r=compare_unknown(asset,oid,intent,q,lambda *a,**kw:dict(scope,rows=rows),journal,issuance=issue,trade_time_unit='ms',snapshot=refresh)
                ok=name in ('terminal-before-receipt','terminal-after-receipt','late-local','normal','late-reversed')
                assert r['mapping']['status']==('order_conflict' if not stock and name=='bad-first-new' else 'candidate_only'),r
                assert r['venue']['matched']==ok,(name,r)
                assert r['local']['matched']==(ok and name not in ('terminal-before-receipt','late-local')),(name,r)
                if name in ('stale-refresh','missing','future','remote-change','regression'):
                    assert r['venue']['reason']=={'stale-refresh':'stale snapshot','missing':'unverified_time','future':'time_conflict','remote-change':'remote_conflict','regression':'cumulative_conflict'}[name],r
                assert before==(p.dump(),p.db.total_changes,p.venue.db.total_changes)
            def capture(n,t,status=None,update=None):
                row=snap(n)
                if status:row['status']=status if stock else status.upper()
                u=update or t-1
                if stock:row['updated_at']=f'1970-01-01T00:{u//60:02}:{u%60:02}Z'
                else:row['updateTime']=u*1000
                return dict(query,row=row,observed_ns=t*10**9)
            old=capture(1,122,'canceled');same=capture(1,132,'canceled',121)
            run('terminal-before-receipt',[f],old,same)
            assert p.resume(122)
            run('terminal-after-receipt',[f],old,same)
            run('reopen',[f],old,capture(1,132))
            run('terminal-switch',[f],old,capture(1,132,'expired'))
            run('stale-reopen',[f],old,capture(1,132,update=120))
            run('stale-refresh',[f],old,capture(1,132,'canceled',update=120))
            run('bad-first-new',[f],capture(1,122,'new'),capture(1,132))
            other=capture(1,132);other['row']['id' if stock else 'orderId']=str(UUID(int=999)) if stock else 2
            run('remote-change',[f],old,other)
            p.venue.trade(180,ticks);full=capture(2,182)
            run('late-local',[f,g],capture(1,122),full)
            assert p.reconcile(182)
            run('cancel-to-filled',[f,g],old,full)
            run('expired-to-filled',[f,g],capture(1,122,'expired'),full)
            run('regression',[f],full,capture(1,192))
            missing=deepcopy(full);missing['row'].pop('updated_at' if stock else 'updateTime')
            run('missing',[f,g],capture(1,122),missing)
            run('early-update',[f,g],capture(1,122),capture(2,182,update=179))
            run('future',[f,g],capture(1,122),capture(2,182,update=183))
            run('normal',[f,g],capture(1,122),full)
            run('late-reversed',[f,g],full,capture(2,192,update=181),True)