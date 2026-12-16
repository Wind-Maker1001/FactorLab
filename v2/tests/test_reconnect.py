from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

from test_account_admission import image, session


def execution(row):
    return {k:row.get(k) for k in ('oid','remote','symbol','qty','price','fee','executed_at','settle_at','allocation_seq')}


class Reconnect(TestCase):
    def opened(self, asset):
        root = Path(self.enterContext(TemporaryDirectory()))
        h,t,w = session(root,asset)
        with h:
            h.tick(60,t)
            h.portfolio.checkpoint()
        h,t,w = session(root,asset)
        self.enterContext(h)
        facts = image(root,asset,w)
        w.account_snapshot = Mock(side_effect=lambda challenge:dict(facts,challenge=challenge))
        w.sent = []
        def send(req):
            w.sent.append(req['oid'])
            ack = dict(w.ack,oid=req['oid'],symbol=req['symbol'],accepted_at=180,
                       remote=req['oid']+'-r' if asset=='stock' else len(w.sent)+17)
            facts['acceptances'][req['oid']] = dict(symbol=req['symbol'],remote=ack['remote'])
            facts['open_orders'][req['oid']] = dict({k:req[k] for k in
                ('symbol','qty','limit','tif','reduce_only')},remote=ack['remote'],filled=0)
            return ack
        w.send = send
        return h,t,w,facts

    def test_reconnect(self):
        for asset in ('stock','perp'):
            for mode in ('marks','offline','generation','timeout','delayed','partial','terminal'):
                with self.subTest(asset=asset,mode=mode):
                    h,t,w,facts = self.opened(asset)
                    p = h.portfolio
                    self.assertTrue(p.resume(65))
                    if mode=='marks':
                        self.assertTrue(h.tick(120,t))
                        self.assertGreaterEqual(w.account_snapshot.call_count,3)
                        self.assertEqual(w.sent,['Y-120'])
                        continue
                    if mode in ('offline','delayed'):
                        p.venue.online=False
                        self.assertFalse(p.resume(70))
                        p.venue.online=True
                    if mode=='generation':
                        w.generation+=1
                    if mode=='timeout':
                        reports=w.reports
                        w.reports=Mock(side_effect=ConnectionError)
                        with self.assertRaises(ConnectionError):p.resume(70)
                        w.reports=reports
                    if mode in ('terminal','delayed'):
                        fill=dict(w.fill,qty=2,fee='0.10')
                        w.history = [dict(fill)]
                        facts.update(through=2,positions={'X':2},open_orders={},
                                     cash='9799.90' if asset=='stock' else '9999.90',
                                     executions={'X-f1':execution(fill)})
                        if mode=='terminal':w.add(w.end)
                    else:
                        if mode=='partial':
                            w.history = [dict(w.fill)]
                            w.add(w.fill)
                            facts.update(through=1,positions={'X':1},executions={'X-f1':execution(w.fill)})
                            facts['open_orders']['X-60'].update(qty=1,filled=1)
                        facts['cash']='10'
                    self.assertFalse(h.tick(120,t))
                    self.assertFalse(w.sent)
                    if mode in ('terminal','delayed'):
                        if mode=='delayed':w.add(w.end)
                        w.add(fill)
                    elif mode=='partial':facts['cash']='9899.95' if asset=='stock' else '9999.95'
                    else:facts['cash']='10000'
                    self.assertTrue(h.tick(180,t))
                    self.assertEqual(w.sent,['Y-180'])
                    self.assertTrue(p.resume(181))
                    self.assertEqual(w.sent,['Y-180'])

    def test_ready_capture_race(self):
        for asset in ('stock','perp'):
            for mode in ('during_capture','generation','before_send'):
                with self.subTest(asset=asset,mode=mode):
                    h,t,w,facts=self.opened(asset)
                    p=h.portfolio
                    reports=w.reports
                    def interrupt(after):
                        if 'Y-120' in p.account.pending:raise TimeoutError
                        return reports(after)
                    w.reports=interrupt
                    with self.assertRaises(TimeoutError):h.tick(120,t)
                    w.reports=reports
                    self.assertEqual(p.account.pending['Y-120']['status'],'READY')
                    fill=dict(w.fill,qty=2,fee='0.10')
                    w.history = [dict(fill)]
                    def capture(challenge):
                        if mode=='during_capture':w.add(w.end)
                        if mode=='generation':w.generation+=1
                        return dict(facts,challenge=challenge)
                    w.account_snapshot=capture
                    clock=p._adapter._clock
                    if mode=='before_send':
                        def advance():
                            w.add(w.end)
                            return clock()
                        p._adapter._clock=advance
                    self.assertFalse(p.resume(121))
                    self.assertEqual(p.account.pending['Y-120']['status'],'READY')
                    self.assertFalse(w.sent)
                    p._adapter._clock=clock
                    if mode!='generation':
                        self.assertEqual(p.account.pending['X-60']['status'],'AWAITING_FILLS')
                        w.add(fill)
                        facts.update(through=2,positions={'X':2},open_orders={},executions={'X-f1':execution(fill)},
                                     cash='9799.90' if asset=='stock' else '9999.90')
                    w.account_snapshot=lambda challenge:dict(facts,challenge=challenge)
                    self.assertTrue(p.resume(122))
                    self.assertTrue(p.resume(123))
                    self.assertEqual(w.sent,['Y-120'])

    def test_batch(self):
        for asset in ('stock','perp'):
            for mode in ('feed','generation','unknown','stable'):
                with self.subTest(asset=asset,mode=mode):
                    h,t,w,facts=self.opened(asset)
                    p=h.portfolio
                    send=w.send
                    def first(req):
                        ack=send(req)
                        if req['symbol']=='Y':
                            if mode=='feed':
                                w.add(w.ack)
                                facts['through']=1
                            if mode=='generation':w.generation+=1
                            if mode=='unknown':
                                w.add(ack)
                                facts['through']=1
                                return None
                        return ack
                    w.send=first
                    result=p.minute(120,{'Y':t['Y'],'Z':t['Y']},{'Y':{'B':2},'Z':{'A':2}})
                    self.assertEqual(result,mode=='stable')
                    if mode!='stable':
                        self.assertEqual(w.sent,['Y-120'])
                        self.assertEqual(p.account.pending['Z-120']['status'],'READY')
                    self.assertTrue(p.resume(121))
                    self.assertTrue(p.resume(122))
                    self.assertEqual(w.sent,['Y-120','Z-120'])
