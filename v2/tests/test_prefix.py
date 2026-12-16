from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from fl2.host import Host
from fl2.exchange import Exchange
from fl2.execution import Journal
from fl2.ledger import Pool
from fl2.portfolio import Portfolio
from test_simulation_pair import strategy
from fl2.portfolio import ReportConflict
import shutil

class Prefix(TestCase):
    def test_checkpoint_receipts_and_unconsumed_tail(self):
        for asset in ('stock', 'perp'):
            with self.subTest(asset=asset), TemporaryDirectory() as tmp:
                root = Path(tmp)
                pool = root/f'{asset}-pool.sqlite'
                ticks = {'X':dict(price=100 if asset=='stock' else 100000, volume=2, tradable=True)}
                with Portfolio(root, asset) as p:
                    p.checkpoint()
                    empty, = p.db.execute('SELECT body FROM checkpoint').fetchone()
                    p.venue.trade(60, ticks)
                with Portfolio(root, asset) as p:
                    self.assertEqual(p.account.remote_cursor, 0)
                    self.assertTrue(p.reconcile(60))
                    self.assertEqual(p.account.remote_cursor, 1)
                    p.checkpoint()
                    first, = p.db.execute('SELECT body FROM checkpoint').fetchone()
                    p.venue.trade(120, ticks)
                    self.assertTrue(p.reconcile(120))
                    with self.assertRaises(InterruptedError):
                        p.checkpoint(interrupt=True)
                with Portfolio(root, asset) as p:
                    self.assertEqual(p.account.remote_cursor, 2)
                    p.checkpoint()
                for body in (empty, first):
                    with closing(sqlite3.connect(pool)) as db, db:
                        db.execute('UPDATE checkpoint SET body=?', (body,))
                    with self.assertRaisesRegex(ReportConflict, 'Pool receipts exceed restored cursor'):
                        Portfolio(root, asset)

    def test_legacy_duplicate(self):
        for asset in ('stock','perp'):
            root=Path(self.enterContext(TemporaryDirectory()))
            market=root/f'{asset}-market.sqlite'
            with Journal(root/f'{asset}-pool.sqlite',Pool(asset,10000)) as j:
                j.append(dict(kind='opening',cash='10000'))
                Exchange(market,j.account.market).db.close()
            ticks={'X':dict(price=100 if asset=='stock' else 100000,volume=2,tradable=True)}
            with Host(root,asset,{'A':(1,strategy)}) as h:
                h.tick(60,ticks);h.tick(120,ticks);p=h.portfolio
                with p.venue.db as db:db.execute('insert into reports(seq,body) select 5,body from reports where seq=4')
                assert p.reconcile(121);p.checkpoint()
            with Portfolio(root,asset) as p:
                assert p.account.simulation_id is None and p.account.position('X')==2 and p.account.remote_cursor==5
            with closing(sqlite3.connect(market)) as db, db:
                db.execute("update reports set body=json_set(body,'$.qty',1) where seq=5")
            with self.assertRaisesRegex(ReportConflict,'conflicting Exchange report 5'):Portfolio(root,asset)

    def test_recovery(self):
        for asset in ('stock','perp'):
            for saved in (False,True):
                root=Path(self.enterContext(TemporaryDirectory()))
                calls=[]
                def decide(*args):calls.append(args[1]);return strategy(*args)
                def host():return Host(root,asset,{'A':(1,decide)})
                ticks={'X':dict(price=100 if asset=='stock' else 100000,volume=2,tradable=True)}
                market=root/f'{asset}-market.sqlite'
                with host() as h:
                    p=h.portfolio;send=p.venue.send
                    def lost(*args):send(*args);raise ConnectionError
                    with patch.object(p.venue,'send',lost):
                        try:h.tick(60,ticks)
                        except ConnectionError:pass
                    assert p.account.pending['X-60']['status']=='UNKNOWN'
                    if saved:p.checkpoint()
                shutil.copyfile(market,root/'early')
                with host() as h:h.portfolio.venue.trade(120,ticks)
                with host() as h:
                    p=h.portfolio
                    with patch.object(p.venue,'send',side_effect=AssertionError):
                        assert p.resume(120) and p.resume(120)
                        assert p.account.position('X')==2 and not p.account.pending
                        assert h.tick(180,ticks)
                    if saved:p.checkpoint()
                with host() as h:assert h.portfolio.reconcile(180)
                with closing(sqlite3.connect(market)) as db, db:
                    assert db.execute('select max(seq) from reports').fetchone()==(5,)
                    db.execute("update reports set body=json_set(body,'$.qty',1) where seq=4")
                for msg in ('conflicting Exchange report 4','missing original Exchange report 3'):
                    with patch.object(Exchange,'__init__',side_effect=AssertionError),self.assertRaisesRegex(ReportConflict,msg):host()
                    assert calls==[60,180]
                    if msg.startswith('conflicting'):(root/'early').replace(market)

