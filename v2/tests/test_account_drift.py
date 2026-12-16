from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

from test_external_execution import session


class Drift(TestCase):
    def test_account_changes_without_delivery(self):
        for asset in ('stock','perp'):
            for path in ('new','ready','reconnect'):
                for mode in ('clean','deposit','withdraw','manual_open','manual_fill','position'):
                    with self.subTest(asset=asset,path=path,mode=mode), TemporaryDirectory() as tmp:
                        self.exercise(Path(tmp),asset,path,mode)

    def exercise(self,root,asset,path,mode):
        if path == 'ready':
            h,t,w = session(root,asset)
            with h:
                p = h.portfolio
                reports = w.reports
                def interrupt(after):
                    if 'X-60' in p.account.pending:
                        raise ConnectionError
                    return reports(after)
                w.reports = interrupt
                with self.assertRaises(ConnectionError):
                    h.tick(60,t)
                p.checkpoint()
        h,t,w = session(root,asset)
        with h:
            p = h.portfolio
            w.send = Mock(wraps=w.send)
            facts = {}
            def drift():
                remote = 'manual-r' if asset=='stock' else 42
                if mode=='deposit':facts['cash']='11000'
                if mode=='withdraw':facts['cash']='10'
                if mode=='manual_open':
                    facts['open_orders']={'manual':dict(symbol='X',remote=remote,qty=2,filled=0,
                        limit=str(t['X']['price']),tif='GTC',reduce_only=False)}
                if mode in ('position','manual_fill'):facts['positions']={'X':2}
                if mode=='manual_fill':
                    facts['cash']='9799.90' if asset=='stock' else '9999.90'
                    facts['executions']={'manual-f':dict(oid='manual',symbol='X',remote=remote,
                        qty=2,price=str(t['X']['price']),fee='0.10',executed_at=59,settle_at=None)}
            snapshot = Mock(side_effect=lambda token:dict(w.opening_snapshot(token),**facts))
            w.account_snapshot = snapshot
            reserve = p.account.reserved
            if path=='ready':
                self.assertGreater(reserve,0)
                clock = p._adapter._clock
                def change_before_send():
                    drift()
                    return clock()
                p._adapter._clock = change_before_send
                ok = p.resume(61)
                p._adapter._clock = clock
            else:
                self.assertTrue(p.resume(1))
                drift()
                if path=='reconnect':w.generation+=1
                ok = h.tick(60,t)
            self.assertGreaterEqual(snapshot.call_count,2)
            self.assertEqual(len({c.args[0] for c in snapshot.call_args_list}),snapshot.call_count)
            self.assertEqual(ok,mode=='clean')
            if not ok:
                w.send.assert_not_called()
                self.assertEqual(p.account.reserved,reserve)
                facts.clear()
                if path=='ready':
                    self.assertEqual(p.account.pending['X-60']['status'],'READY')
                    self.assertTrue(p.resume(62))
                else:
                    self.assertEqual(p.account.decision_time,-1)
                    self.assertTrue(h.tick(60,t))
            self.assertTrue(p.resume(63))
            w.send.assert_called_once()

    def test_batch_drift_and_timeout(self):
        for asset in ('stock','perp'):
            for mode in ('normal','cash','timeout'):
                with self.subTest(asset=asset,mode=mode), TemporaryDirectory() as tmp:
                    h,t,w = session(Path(tmp),asset)
                    with h:
                        p = h.portfolio
                        orders = {}
                        sent = []
                        blocked = mode!='normal'
                        def snapshot(token):
                            facts = w.opening_snapshot(token)
                            if blocked and sent:
                                if mode=='timeout':raise TimeoutError
                                facts['cash']='10'
                            return dict(facts,open_orders=orders.copy(), acceptances={i:dict(symbol=o['symbol'],remote=o['remote']) for i,o in orders.items()})
                        def send(req):
                            sent.append(req['oid'])
                            remote = req['oid']+'-r' if asset=='stock' else 10+len(sent)
                            order = {k:req[k] for k in ('symbol','qty','limit','tif','reduce_only')}
                            orders[req['oid']] = dict(order,remote=remote,filled=0)
                            return dict(w.ack,oid=req['oid'],symbol=req['symbol'],remote=remote)
                        w.account_snapshot = snapshot
                        w.send = send
                        ok = p.minute(60,t,{'X':{'A':2},'Y':{'B':2}})
                        self.assertEqual(ok,not blocked)
                        if blocked:
                            self.assertEqual(sent,['X-60'])
                            self.assertEqual(p.account.pending['Y-60']['status'],'READY')
                            reserve = p.account.reserved
                            self.assertFalse(p.resume(61))
                            self.assertEqual(p.account.reserved,reserve)
                            blocked = False
                        self.assertTrue(p.resume(62))
                        self.assertTrue(p.resume(63))
                        self.assertEqual(sent,['X-60','Y-60'])
