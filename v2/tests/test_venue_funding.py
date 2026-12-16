import sqlite3, tempfile, unittest
from pathlib import Path
from contextlib import closing
from fl2.execution import Book, Venue, execute


def decide(asset,t,forecast,state,config):
    return {'A':dict(weight='0.02',expires_at=t+60)},state


class VenueFunding(unittest.TestCase):
    def pair(self,asset):
        tmp=tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        paths=tuple(root/n for n in ('book.sqlite','venue.sqlite'))
        for db in paths:
            with closing(sqlite3.connect(db)) as con:con.execute('PRAGMA journal_mode=WAL')
        with Book(paths[0],asset) as b:
            v=Venue(paths[1],asset);b.callback(v.db.close)
            for t in (60,120):
                list(execute(b,v,[(dict(time=t,price='100.01',volume=5,tradable=True),None)],{},decide))
                if t==60:b.checkpoint()
        return paths

    def test_funding_restart(self):
        paths=self.pair('perp')
        tick=dict(time=180,price='100.01',volume=5,tradable=True,funding='0.001')
        v=Venue(paths[1],'perp')
        with closing(v.db) as db:
            db.execute("CREATE TEMP TRIGGER fail BEFORE UPDATE ON balance BEGIN SELECT RAISE(ABORT,'interrupt'); END")
            with self.assertRaisesRegex(sqlite3.IntegrityError,'interrupt'):v.trade(tick)
            self.assertEqual(db.execute('SELECT count(*) FROM funding_receipts').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT time FROM clock').fetchone()[0],120)
        v=Venue(paths[1],'perp')
        with closing(v.db):v.trade(tick)
        with Book(paths[0],'perp') as b:
            v=Venue(paths[1],'perp');b.callback(v.db.close)
            list(execute(b,v,[(tick,None),(tick,None)],{},decide));b.checkpoint()
            self.assertEqual(v.db.execute('SELECT charge,cash_before,cash_after FROM funding_receipts').fetchall(),
                             [('0.10','9999.95','9999.85')])
            self.assertEqual(v.db.execute('SELECT count(*) FROM facts').fetchone()[0],2)

    def test_same_mark_fills(self):
        paths=self.pair('perp');v=Venue(paths[1],'perp')
        with closing(v.db) as db:
            for oid in ('a','b'):v.send(oid,dict(qty=1,limit='101',reduce_only=False))
            tick=dict(time=180,price='100.01',volume=2,tradable=True,funding='0.001')
            v.trade(tick);v.trade(tick)
            self.assertEqual(db.execute('SELECT position,charge FROM funding_receipts').fetchall(),[(1,'0.10')])
            self.assertEqual(db.execute('SELECT position,cash FROM balance').fetchone(),(3,'9999.75'))
            self.assertEqual([e['oid'] for e in v.facts(4)],['a','b'])

