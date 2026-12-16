import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from test_external_execution import session


NS = 1_000_000_000


class DispatchDeadline(TestCase):
    def test_deadlines(self):
        for asset in ('stock','perp'):
            for bound in ('send_before','end'):
                for mode in ('before','equal','after','logical','independent','batch','lost','early'):
                    with self.subTest(asset=asset,bound=bound,mode=mode), TemporaryDirectory() as tmp:
                        self.exercise(Path(tmp),asset,bound,mode)

    def exercise(self,root,asset,bound,mode):
        shared = mode!='independent'
        h,t,w = session(root,asset,shared_utc=shared)
        with h:
            p=h.portfolio
            targets={'X':{'A':2}}
            if mode=='batch':targets['Y']={'B':2}
            limits={'send_before':140, bound:130}
            w.account_snapshot=lambda token: None if p.account.pending else w.opening_snapshot(token)
            self.assertFalse(p.minute(120,t,targets,**limits))
            reserve=p.account.reserved
            self.assertGreater(reserve,0)
            p.checkpoint()
        if shared:
            with self.assertRaisesRegex(ValueError,'clock basis'):
                session(root,asset,shared_utc=False)
        h,t,w = session(root,asset,shared_utc=shared)
        with h:
            p=h.portfolio
            orders={}
            sends=[]
            captures=[]
            clock=[129*NS]
            p._adapter._clock=lambda:clock[0]
            def snapshot(token):
                captures.append(token)
                snap=dict(w.opening_snapshot(token),open_orders=orders.copy(), acceptances={i:dict(symbol=o['symbol'],remote=o['remote']) for i,o in orders.items()})
                if len(captures)==2:
                    if mode=='logical':p.venue.quotes(130,t)
                    clock[0]=130*NS+{'before':-1,'lost':-1,'batch':-1,'after':1,
                                     'logical':-1,'independent':100*NS}.get(mode,0)
                if len(captures)==3:
                    clock[0]=130*NS
                return snap
            w.account_snapshot=snapshot
            def send(request):
                sends.append(request)
                if mode=='lost':raise TimeoutError
                orders['X-120']=dict({k:request[k] for k in ('symbol','qty','limit','tif','reduce_only')},
                                     remote=w.ack['remote'],filled=0)
                return dict(w.ack,oid='X-120',accepted_at=129)
            w.send=send
            if mode=='lost':
                with self.assertRaises(TimeoutError):p.resume(129)
            else:
                self.assertTrue(p.resume(130 if mode=='early' else 129))
            self.assertEqual(len(captures),1 if mode=='early' else 3 if mode=='batch' else 2)
            expect_send=mode in ('before','lost','batch','independent')
            self.assertEqual([r['oid'] for r in sends],['X-120'] if expect_send else [])
            if expect_send:
                expected=230*NS if not shared else 130*NS-1
                self.assertEqual(sends[0]['attempt_ns'],expected)
                self.assertEqual(p.account.pending['X-120']['attempt']['attempt_ns'],expected)
            events=[json.loads(raw) for raw, in p.db.execute('SELECT body FROM events ORDER BY seq')]
            unsent=[(e['oid'],e['ended_at']) for e in events if e.get('reason')=='unsent']
            self.assertEqual(unsent,[('Y-120',130)] if mode=='batch' else [] if expect_send else [('X-120',130)])
            self.assertEqual([e['oid'] for e in events if e['kind']=='sending'],[r['oid'] for r in sends])
            remaining=reserve/len(targets) if expect_send else 0
            self.assertEqual(p.account.reserved,remaining)
        h,t,w=session(root,asset,shared_utc=shared)
        with h:
            p=h.portfolio
            w.send=self.fail
            w.account_snapshot=lambda token:dict(w.opening_snapshot(token),open_orders=orders.copy(), acceptances={i:dict(symbol=o['symbol'],remote=o['remote']) for i,o in orders.items()})
            w.query=lambda symbol,oid:dict(w.scope,symbol=symbol,oid=oid,outcome='not_found')
            self.assertEqual(p.resume(141),mode!='lost')
            self.assertEqual(p.account.reserved,remaining)
            if expect_send:
                self.assertEqual(p.account.pending['X-120']['status'],'UNKNOWN' if mode=='lost' else 'LIVE')
            else:self.assertFalse(p.account.pending)
