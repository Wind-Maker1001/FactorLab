from pathlib import Path
from contextlib import closing
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import sqlite3
from fl2.host import Host
from fl2.portfolio import ReportConflict


def backup(db, path):
    with closing(sqlite3.connect(path)) as copy:
        db.backup(copy)


class Tail(TestCase):
    def test_tail(self):
        for asset in ('stock','perp'):
            for mode in ('direct','caught','gap'):
                with self.subTest(asset=asset,mode=mode), TemporaryDirectory() as tmp:
                    self.exercise(Path(tmp),asset,mode)

    def exercise(self,root,asset,mode):
        calls=[]
        def decide(m,now,*args):
            calls.append(now)
            return {'A':dict(symbol='X',quantity=2,expires_at=now+60)},{}
        def host(a=asset):return Host(root,a,{'A':(1,decide)})
        def ticks(a=asset):return {'X':dict(price=100 if a=='stock' else 100000,volume=2,tradable=True)}
        oid='X-60'
        with host() as h:
            p=h.portfolio;v=p.venue;send=v.send
            backup(v.db,root/'old')
            def lost(*args):
                send(*args)
                raise ConnectionError
            with patch.object(v,'send',lost),self.assertRaises(ConnectionError):h.tick(60,ticks())
            p.checkpoint();backup(v.db,root/'good');reserve=p.account.reserved
        calls.clear()
        def blocked(h,first):
            p=h.portfolio;v=p.venue
            def state():return p.dump(),p.db.total_changes,v.db.total_changes,v.time,v.report_tail
            before=state()
            with patch.object(v,'send',side_effect=AssertionError),patch.object(v,'trade',side_effect=AssertionError):
                if first:
                    with self.assertRaises(ReportConflict):p.resume(61)
                with self.assertRaises(ReportConflict):h.tick(120,ticks())
                with self.assertRaises(ReportConflict):p.minute(120,ticks(),{})
                with self.assertRaises(ReportConflict):p.cancel(oid,120)
            self.assertEqual(before,state());self.assertEqual(calls,[])
            self.assertEqual(p.account.pending[oid]['status'],'UNKNOWN');self.assertEqual(p.account.reserved,reserve)
        with host() as h:
            v=h.portfolio.venue
            if mode=='gap':
                with patch.object(v,'facts',return_value=iter(())):self.assertFalse(h.portfolio.resume(61))
            else:
                with closing(sqlite3.connect(root/'old')) as old:old.backup(v.db)
                blocked(h,mode=='caught')
                other='perp' if asset=='stock' else 'stock'
                with host(other) as peer:
                    peer.tick(120,ticks(other));self.assertIn('X-120',peer.portfolio.account.pending)
                calls.clear()
        if mode!='gap':
            try:reopened=host()
            except ReportConflict:pass
            else:
                with reopened:blocked(reopened,False)
            with closing(sqlite3.connect(root/'good')) as good:backup(good,root/f'{asset}-market.sqlite')
        with host() as h:
            p=h.portfolio
            with patch.object(p.venue,'send',side_effect=AssertionError):
                h.tick(120,ticks());self.assertTrue(p.resume(121))
            self.assertEqual(calls,[120]);self.assertEqual(p.account.position('X'),2)
            self.assertFalse(p.account.pending);self.assertEqual(p.account.reserved,0)
            self.assertEqual(p.account.remote_cursor,p.venue.report_tail)
            self.assertEqual(p.db.execute("select count(*) from events where body like '%confirmed_absent%'").fetchone()[0],0)
