from decimal import Decimal
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fl2.execution import FillConflict
from fl2.host import Host


class Conflicts(TestCase):
    def test_conflicts(self):
        for asset in ('stock','perp'):
            for mode in ('batch','page','restart','unknown','ready'):
                with self.subTest(asset=asset,mode=mode), TemporaryDirectory() as root:
                    self.exercise(root,asset,mode)

    def exercise(self,root,asset,mode):
        calls = []
        def decide(a,t,f,s,c):
            calls.append(t)
            return {'A':dict(symbol='X',quantity=2,expires_at=t+60)},s
        args = root,asset,{'A':(1,decide)}
        ticks = {'X':dict(price=100 if asset=='stock' else 100000,volume=5,tradable=True)}
        with Host(*args) as h:
            p = h.portfolio
            v = p.venue
            if mode=='unknown':
                send = v.send
                def lost(*args):
                    send(*args)
                    raise ConnectionError
                with patch.object(v,'send',lost), self.assertRaises(ConnectionError):
                    h.tick(60,ticks)
            else:
                h.tick(60,ticks)
            start = p.account.remote_cursor
            v.trade(120,ticks)
            fill, = [e for e in v.facts(start) if e['kind']=='fill']
            fill.pop('seq')
            if mode in ('restart','ready'):
                self.assertTrue(p.resume(120))
                with v.db:
                    v.report(**dict(fill,fee='0.1000',received_at=121))
                self.assertTrue(p.reconcile(122))
                self.assertEqual(p.account.fees,Decimal('0.10'))
                if mode=='ready':
                    append = p.append
                    def interrupt(e):
                        append(e)
                        if e['kind']=='decision':
                            raise InterruptedError
                    with patch.object(p,'append',interrupt),self.assertRaises(InterruptedError):
                        p.minute(130,ticks,{'X':{'A':3}})
                start = p.account.remote_cursor
            with v.db:
                if mode=='page':
                    for _ in range(254):
                        v.report(**fill)
                v.report(**dict(fill,fee='0.12'))
            if mode=='page':
                with self.assertRaises(FillConflict):
                    p.reconcile(135)
                self.assertEqual(p.account.remote_cursor,start+256)
                start += 256
            p.checkpoint()
        with Host(*args) as h:
            p = h.portfolio
            a,v = p.account,p.venue
            if mode in ('ready','unknown'):
                self.assertEqual(next(iter(a.pending.values()))['status'],mode.upper())
                self.assertGreater(a.reserved,0)
            before = p.dump()
            with patch.object(v,'send') as send, patch.object(v,'absent') as absent:
                for op in (lambda:p.reconcile(140),lambda:p.resume(140),lambda:h.tick(140,ticks)):
                    with self.assertRaisesRegex(FillConflict,'conflicting fill'):
                        op()
                    self.assertEqual(a.remote_cursor,start)
                    self.assertEqual(p.dump(),before)
                send.assert_not_called()
                absent.assert_not_called()
            self.assertEqual(calls,[60])
            for control in (p.stop,p.halt):
                control(150)
                self.assertFalse(p.resume(150))
                with self.assertRaises(FillConflict):
                    p.reconcile(150)
                self.assertEqual(a.remote_cursor,start)
            self.assertEqual(a.fees,Decimal('0.10') if mode in ('page','restart','ready') else 0)

    def test_economic_fields(self):
        from fl2.execution import _same_fill
        fill = dict(oid='a',symbol='X',qty=1,price='10',fee='0.03',executed_at=10,settle_at=25)
        for field,value in dict(oid='b',symbol='Y',qty=-1,price='11',fee='0.04',executed_at=11,settle_at=26).items():
            self.assertFalse(_same_fill(fill,dict(fill,**{field:value})),field)
        self.assertTrue(_same_fill(fill,dict(fill,price='10.00',fee='0.030',seq=37,received_at=99)))
