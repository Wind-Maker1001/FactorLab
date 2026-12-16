import json
from copy import deepcopy
from uuid import uuid4
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fl2.host import Host
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
from synthetic_orders import SyntheticOrders


class Wire:
    generation = 0

    def __init__(self, root, asset, mode):
        self.root, self.mode = root, mode
        self.scope = dict(venue='alpaca' if asset=='stock' else 'usdm', environment='paper', account='acct')
        self.queries = []
        self.accepted = set()
        if not (root/'X-60').exists():
            self.account_snapshot = self.opening_snapshot

    def query_funding(self, request):
        return dict(request, complete=True, authoritative=True, account_lifetime=True, payments=[])

    def opening_snapshot(self, challenge):
        basis = 'stock_cash' if self.scope['venue']=='alpaca' else 'usdm_wallet'
        return dict(self.scope, challenge=challenge, complete=True, through=0,
                    account_cut=uuid4().hex, account_lifetime=True, acceptances={}, funding_income=[],
                    cash_basis=basis, cash='10000.00', positions={}, open_orders={}, executions={})

    def admission_snapshot(self, request):
        if self.account_snapshot is None:
            return None
        image = self.account_snapshot(request['challenge'])
        if image is None:
            return None
        cut = uuid4().hex
        proof = dict(self.scope, oid=request['oid'], symbol=request['symbol'], challenge=request['challenge'],
                     account_cut=cut, through=image['through'], outcome='history', account_lifetime=True,
                     complete=True, ever_accepted=request['oid'] in self.accepted)
        return deepcopy(dict(image, account_cut=cut, history=proof))

    def send(self, attempt):
        if self.mode=='before':
            os._exit(71)
        self.account_snapshot = None
        with (self.root/attempt['oid']).open('x') as f:
            json.dump(attempt,f)
        self.accepted.add(attempt['oid'])
        if self.mode=='lost':
            raise TimeoutError

    def reports(self, after):
        return ()

    def query(self,symbol,oid):
        self.queries.append(oid)
        if self.mode=='failed':
            raise TimeoutError
        scope=dict(self.scope,symbol=symbol,oid=oid)
        if not (self.root/oid).exists():
            return dict(scope,outcome='not_found')
        stock=self.scope['venue']=='alpaca'
        if stock:
            row = dict(client_order_id=oid, symbol='X', id='X-remote', side='buy', qty='2', filled_qty='1',
                       type='limit', time_in_force='gtc', limit_price='100', submitted_at='1970-01-01T01:01:00+01:00')
        else:
            row = dict(clientOrderId=oid, symbol='X', orderId=1, side='BUY', origQty='.002', executedQty='.001',
                       type='LIMIT', timeInForce='GTC', price='100000', time=60000, positionSide='BOTH',
                       reduceOnly=False, status='PARTIALLY_FILLED', cumQuote='100')
        if self.mode=='foreign':
            scope['account']='other'
        return dict(scope,outcome='found',row=row,observed_ns=90000000000)


def setup(root,asset,mode, *, shared_utc=True):
    calls=[]
    def strategy(k):
        def decide(m,t,*args):
            calls.append((k,t))
            return {k:dict(symbol='X' if k=='A' else 'Y',quantity=2 if k=='A' or t>60 else 0,expires_at=t+60)},{}
        return decide
    strategies={k:(1,strategy(k)) for k in 'AB'}
    ticks={s:dict(price=100 if asset=='stock' else 100000,volume=1,tradable=True) for s in 'XY'}
    wire=Wire(root,asset,mode)
    adapter=SyntheticOrders(asset,wire,lambda:59999999997,shared_utc=shared_utc)
    return strategies,ticks,wire,adapter,calls


def child(root,asset,mode):
    strategies,ticks,wire,adapter,_=setup(root,asset,mode)
    with Host(root,asset,strategies,adapter=adapter) as h:
        try:h.tick(60,ticks)
        except TimeoutError:
            h.pause('A',61)
            h.portfolio.checkpoint()
            os._exit(72)


class Restart(TestCase):
    def test_submission_non_acceptance(self):
        for asset in ('stock', 'perp'):
            with self.subTest(asset=asset), TemporaryDirectory() as tmp:
                root = Path(tmp)
                _, ticks, wire, adapter, _ = setup(root, asset, 'failed')
                sent, rows, seen = [], [], []
                def decide(m, t, forecast, state, context):
                    seen.append([dict(e) for e in context['order_view']['changes']])
                    if t != 60:
                        return {}, state
                    order = dict(symbol='X', key='first', qty=2, limit=ticks['X']['price'])
                    return {'A': dict(orders=[order], expires_at=120)}, state
                decide.order_view = True
                strategies = {'A': (1, decide)}
                wire.send = sent.append
                wire.reports = lambda after: rows[after:]
                wire.account_snapshot = lambda ch: dict(wire.opening_snapshot(ch), through=len(rows))
                with Host(root, asset, strategies, adapter=adapter) as h:
                    h.tick(60, ticks)
                    attempt, = sent
                    reserved = h.portfolio.account.reserved
                    self.assertGreater(reserved, 0)
                    proof = dict(wire.scope, kind='not_accepted', symbol='X', oid=attempt['oid'],
                                 attempt=attempt, observed_ns=60000000000, authoritative=True,
                                 accepted=False, will_execute=False, evidence={'status': 422})
                    for bad in (dict(account='other'), dict(attempt=dict(attempt, qty=1)),
                                dict(authoritative=1), dict(will_execute=True), dict(accepted=True)):
                        rows[:] = [dict(proof, delivery=1, **bad)]
                        with self.assertRaisesRegex(ValueError, 'unverified submission'):
                            h.portfolio.resume(90)
                        self.assertEqual(h.portfolio.account.reserved, reserved)
                rows[:] = [dict(proof, delivery=n) for n in (1, 2)]
                with Host(root, asset, strategies, adapter=adapter) as h:
                    self.assertTrue(h.tick(120, ticks))
                    self.assertEqual(h.portfolio.account.reserved, 0)
                    change, = seen[-1]
                    self.assertEqual((change['kind'], change['key']), ('not_accepted', 'first'))
                with Host(root, asset, strategies, adapter=adapter) as h:
                    self.assertTrue(h.tick(180, ticks))
                    self.assertEqual(seen[-1], [])
                    rows.append(dict(wire.scope, delivery=3, kind='accept', oid=attempt['oid'],
                                     symbol='X', remote='late' if asset=='stock' else 1, accepted_at=60))
                    with self.assertRaisesRegex(ValueError, 'contradicts non-acceptance'):
                        h.portfolio.resume(240)
                    self.assertEqual(len(sent), 1)

    def test_transport(self):
        for asset in ('stock','perp'):
            for mode in ('before','lost'):
                with self.subTest(asset=asset,mode=mode), TemporaryDirectory() as tmp:
                    root=Path(tmp)
                    rc=subprocess.run([sys.executable,'-B',str(Path(__file__).resolve()),tmp,asset,mode]).returncode
                    self.assertEqual(rc,71 if mode=='before' else 72)
                    strategies,ticks,wire,adapter,calls=setup(root,asset,'failed')
                    for key in (None,'account','environment'):
                        bad=None
                        if key:
                            foreign=Wire(root,asset,'foreign');foreign.scope[key]='other'
                            bad=SyntheticOrders(asset,foreign,lambda:0)
                        with self.assertRaisesRegex(ValueError,'adapter scope mismatch'):
                            with Host(root,asset,strategies,adapter=bad):pass
                    with Host(root,asset,strategies,adapter=adapter) as h:
                        p=h.portfolio;oid='X-60';order=p.account.pending[oid]
                        attempt=order['attempt']
                        self.assertEqual(attempt['attempt_ns'],59999999997)
                        self.assertEqual(attempt['oid'],oid)
                        self.assertEqual(attempt['account'],'acct')
                        self.assertEqual((root/oid).exists(),mode=='lost')
                        if mode=='lost':self.assertEqual(json.loads((root/oid).read_text()),attempt)
                        else:h.pause('A',61)
                        reserve=p.account.reserved;self.assertGreater(reserve,0)
                        with patch.object(p.venue,'absent',side_effect=AssertionError),patch.object(p.venue,'send',side_effect=AssertionError):
                            for response in ('failed','foreign','found'):
                                wire.mode=response
                                with patch.object(wire,'send',side_effect=AssertionError):
                                    self.assertFalse(p.resume(90))
                                expected='failed' if response=='failed' else ('not_found' if mode=='before' else ('account_conflict' if response=='foreign' else 'candidate_only'))
                                self.assertEqual(adapter.results[oid]['status'],expected)
                                self.assertEqual(p.account.reserved,reserve)
                                self.assertEqual(order['status'],'UNKNOWN')
                            self.assertEqual(wire.queries,[oid]*3)
                            self.assertFalse(h.tick(120,ticks))
                            self.assertEqual(calls,[])
                            self.assertEqual(set(p.account.pending),{oid})
                            self.assertFalse((root/'Y-120').exists())
                            self.assertEqual(p.account.position('X'),0)
                            self.assertEqual(p.account.pending[oid]['status'],'UNKNOWN')
                            self.assertFalse(p.db.execute("select 1 from events where body like '%confirmed_absent%'").fetchone())


if __name__=='__main__':child(Path(sys.argv[1]),*sys.argv[2:])
