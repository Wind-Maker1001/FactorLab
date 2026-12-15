import json
import sqlite3
from contextlib import closing
from pathlib import Path
from decimal import Decimal
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fl2.portfolio import Portfolio, ReportConflict


def ticks(price, rate='0'):
    return {'X':dict(price=price,volume=10,tradable=True,funding=rate)}


class ReportSource(TestCase):
    def test_funding_restart(self):
        with TemporaryDirectory() as root:
            with Portfolio(root,'perp') as p:
                p.minute(60,ticks(100000),{'X':{'A':3}})
                p.minute(120,ticks(100000),{})
                v = p.venue
                v.trade(180,ticks(110000,'.001'))
                before = p.dump(),p.db.total_changes
                facts = v.facts
                def corrupt(after):
                    for e in facts(after):
                        if e['kind']=='funding':
                            self.assertEqual(e['amount'],'0.33')
                            e['amount']='0.03'
                        yield e
                with patch.object(v,'facts',corrupt):
                    for op in (p.reconcile,p.resume):
                        with self.assertRaisesRegex(ReportConflict,'report 6'):
                            op(180)
                        self.assertEqual((p.dump(),p.db.total_changes),before)
                self.assertEqual(p.account.remote_cursor,4)
                p.checkpoint()
            with Portfolio(root,'perp') as p:
                self.assertEqual(p.dump(),before[0])
                self.assertTrue(p.resume(180))
                self.assertTrue(p.reconcile(240))
                self.assertEqual(p.account.remote_cursor,6)
                self.assertEqual(p.account.funding,Decimal('.33'))
                self.assertEqual(p.account.cash,Decimal('9999.52'))

    def test_pages(self):
        for asset,price in [('stock',100),('perp',100000)]:
            with self.subTest(asset=asset),TemporaryDirectory() as root:
                with Portfolio(root,asset) as p:
                    p.minute(60,ticks(price),{'X':{'A':2}})
                    v=p.venue
                    start=p.account.remote_cursor
                    with v.db:
                        for i in range(255):
                            v.report(kind='mark',symbol='X',time=60,price=str(price))
                    v.trade(120,ticks(price))
                    facts=v.facts
                    def corrupt(after):
                        for e in facts(after):
                            if e['kind']=='fill':
                                e['fee']='0.99'
                            yield e
                    with patch.object(v,'facts',corrupt),self.assertRaises(ReportConflict):
                        p.reconcile(120)
                    self.assertEqual(p.account.remote_cursor,start+256)
                    self.assertEqual(p.account.position('X'),0)
                    self.assertGreater(p.account.reserved,0)
                with Portfolio(root,asset) as p:
                    self.assertEqual(p.account.remote_cursor,start+256)
                    p.halt(120)
                    self.assertTrue(p.reconcile(120))
                    self.assertEqual(p.account.position('X'),2)
                    self.assertEqual(p.account.fees,Decimal('.10'))
                    self.assertEqual(p.account.control,'HALTED')

    def test_old_checkpoint_not_rewritten(self):
        with TemporaryDirectory() as root:
            with Portfolio(root,'perp') as p:
                p.minute(60,ticks(100000),{'X':{'A':3}})
                p.minute(120,ticks(100000),{})
                p.venue.trade(180,ticks(110000,'.001'))
                for e in p.venue.facts(p.account.remote_cursor):
                    if e['kind']=='funding':
                        e['amount']='0.03'
                    p.append(e)
                p.checkpoint()
                self.assertEqual(p.account.funding, Decimal('.03'))
                checkpoint = p.db.execute('SELECT seq,body FROM checkpoint').fetchone()
            with self.assertRaisesRegex(ReportConflict, 'conflicting Exchange report'):
                Portfolio(root, 'perp')
            with closing(sqlite3.connect(Path(root)/'perp-pool.sqlite')) as db:
                self.assertEqual(db.execute('SELECT seq,body FROM checkpoint').fetchone(), checkpoint)
