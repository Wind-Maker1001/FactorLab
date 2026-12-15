from decimal import Decimal
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fl2.host import Host


class ReportGap(TestCase):
    def test_history(self):
        for asset in ('stock', 'perp'):
            for mode in ('middle','tail','empty','page'):
                with self.subTest(asset=asset,mode=mode), TemporaryDirectory() as root:
                    self.history(root,asset,mode)

    def history(self,root,asset,mode):
        calls = []
        def decide(a,t,f,s,c):
            calls.append(t)
            return {'A':dict(symbol='X',quantity=2,expires_at=t+60)},s
        args = root,asset,{'A':(1,decide)}
        ticks = {'X':dict(price=100 if asset=='stock' else 100000,volume=10,tradable=True)}
        with Host(*args) as h:
            p = h.portfolio
            h.tick(60,ticks)
            a,v = p.account,p.venue
            start = a.remote_cursor
            v.online = False
            if mode == 'page':
                with v.db:
                    for _ in range(255):
                        v.report(kind='mark',symbol='X',time=60,price=str(ticks['X']['price']))
            v.trade(120,ticks)
            if mode in ('middle','page'):
                v.trade(180,ticks)
            v.online = True
            facts = v.facts
            fill, = [e for e in facts(start) if e['kind']=='fill']
            def incomplete(after):
                for e in facts(after):
                    if mode == 'empty' or e['seq']==fill['seq']:
                        if mode == 'middle' or mode == 'page':
                            continue
                        return
                    yield e
            with patch.object(v,'facts',incomplete):
                self.assertFalse(p.reconcile(180))
                self.assertFalse(p.resume(180))
                self.assertFalse(h.tick(240,ticks))
                self.assertEqual(calls,[60])
                cursor = start if mode=='empty' else fill['seq']-1
                self.assertEqual(a.remote_cursor,cursor)
                self.assertEqual(a.position('X'),0)
                self.assertGreater(a.reserved,0)
                p.checkpoint()
        with Host(*args) as h:
            p = h.portfolio
            a,v = p.account,p.venue
            self.assertEqual(a.remote_cursor,cursor)
            p.stop(240)
            p.halt(240)
            self.assertFalse(p.resume(240))
            self.assertTrue(p.reconcile(240))
            self.assertTrue(p.reconcile(240))
            self.assertEqual(a.remote_cursor,v.report_tail)
            self.assertEqual(a.positions['X'],{'A':2})
            self.assertEqual(a.position('X'),v.position('X'))
            self.assertEqual(a.fees,Decimal(fill['fee']))
            self.assertFalse(a.pending)
            import json
            logged = [json.loads(body) for body, in p.db.execute("SELECT body FROM events WHERE json_extract(body,'$.kind')='fill'")]
            self.assertEqual(logged,[dict(fill,received_at=240)])
            p.clear_halt(300)
            self.assertTrue(h.tick(300,ticks))
            self.assertEqual(calls,[60,300])

    def test_sending(self):
        for asset in ('stock','perp'):
            for state in ('READY','UNKNOWN'):
                with self.subTest(asset=asset,state=state), TemporaryDirectory() as root:
                    self.sending(root,asset,state)

    def sending(self,root,asset,state):
        def decide(a,t,f,s,c):
            return {'A':dict(symbol='X',quantity=2,expires_at=t+60)},s
        args = root,asset,{'A':(1,decide)}
        ticks = {'X':dict(price=100 if asset=='stock' else 100000,volume=10,tradable=True)}
        with Host(*args) as h:
            p = h.portfolio
            append = p.append
            def interrupt(event):
                append(event)
                if event['kind']=='decision':
                    raise InterruptedError
            with patch.object(p,'append',interrupt), self.assertRaises(InterruptedError):
                h.tick(60,ticks)
            v = p.venue
            if state=='UNKNOWN':
                with patch.object(v,'facts',return_value=()):
                    self.assertFalse(p.resume(61))
            else:
                v.trade(61,ticks)
            reserve = p.account.reserved
            with patch.object(v,'facts',return_value=()), patch.object(v,'send') as send, patch.object(v,'absent') as absent:
                self.assertFalse(p.restart(v,62))
                self.assertEqual(p.account.pending['X-60']['status'],state)
                self.assertEqual(p.account.reserved,reserve)
                send.assert_not_called()
                absent.assert_not_called()
            self.assertTrue(p.resume(63))
            self.assertEqual(p.account.pending['X-60']['status'],'LIVE')
            self.assertEqual(sum(e['kind']=='accept' for e in v.facts(0)),1)
