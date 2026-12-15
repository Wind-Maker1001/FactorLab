from contextlib import closing
from pathlib import Path
import json,sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from fl2.host import Host
from fl2.exchange import Exchange
from fl2.execution import Journal
from fl2.portfolio import Portfolio
from fl2.ledger import Pool


def strategy(asset,now,forecast,state,config):
    return {'A':dict(symbol='X',quantity=2,expires_at=now+60)},dict(last=now)


class Pair(TestCase):
    def root(self):return Path(self.enterContext(TemporaryDirectory()))

    def reject(self,root,asset):
        files={p.name:p.read_bytes() for p in root.glob('*.sqlite')}
        with patch.object(Exchange,'__init__',side_effect=AssertionError('opened market for writes')),self.assertRaises(ValueError):
            Host(root,asset,{'A':(1,strategy)})
        self.assertEqual(files,{p.name:p.read_bytes() for p in root.glob('*.sqlite')})

    def test_swap(self):
        for asset in ('stock','perp'):
            for checkpoint in (False,True):
                a,b=self.root(),self.root()
                ids=[]
                for root in (a,b):
                    with Host(root,asset,{'A':(1,strategy)}) as h:
                        h.tick(60,{'X':dict(price=100 if asset=='stock' else 100000,volume=1,tradable=True)})
                        p=h.portfolio
                        ids.append(p.account.simulation_id)
                        if checkpoint:p.checkpoint()
                    with Host(root,asset,{'A':(1,strategy)}) as h:
                        self.assertEqual(h.portfolio.account.simulation_id,ids[-1])
                        self.assertGreater(h.portfolio.account.reserved,0)
                self.assertNotEqual(ids[0],ids[1])
                name=f'{asset}-market.sqlite'
                (b/name).replace(a/name)
                self.reject(a,asset)

    def test_missing(self):
        for suffix in ('market','pool'):
            root=self.root()
            with Portfolio(root,'stock') as p:p.checkpoint()
            (root/f'stock-{suffix}.sqlite').unlink()
            self.reject(root,'stock')

    def test_interrupted(self):
        for obj,method in ((Exchange,'__init__'),(Journal,'append')):
            root=self.root()
            with patch.object(obj,method,side_effect=InterruptedError),self.assertRaises(InterruptedError):
                Portfolio(root,'perp')
            self.reject(root,'perp')
        root=self.root()
        with Portfolio(root,'perp') as p:identity=p.account.simulation_id
        with Host(root,'perp',{'A':(1,strategy)}) as h:self.assertEqual(h.portfolio.account.simulation_id,identity)

    def test_legacy(self):
        for asset in ('stock','perp'):
            root=self.root()
            with Journal(root/f'{asset}-pool.sqlite',Pool(asset,10000)) as j:
                j.append(dict(kind='opening',cash='1234'))
                Exchange(root/f'{asset}-market.sqlite',j.account.market).db.close()
                j.checkpoint()
            with Host(root,asset,{'A':(1,strategy)}) as h:
                p=h.portfolio
                self.assertEqual(p.account.cash,1234)
                self.assertIsNone(p.account.simulation_id)
                p.checkpoint()
                self.assertNotIn('simulation_id',json.loads(p.dump()))
                self.assertFalse(p.venue.db.execute("SELECT 1 FROM sqlite_master WHERE name='simulation'").fetchone())
            other=self.root()
            with Portfolio(other,asset):pass
            market=f'{asset}-market.sqlite'
            (root/market).replace(other/market)
            self.reject(other,asset)

    def test_checkpoint_mismatch(self):
        root=self.root()
        with Portfolio(root,'perp') as p:p.checkpoint()
        with closing(sqlite3.connect(root/'perp-pool.sqlite')) as db,db:
            db.execute("UPDATE checkpoint SET body=json_set(body,'$.simulation_id','different')")
        self.reject(root,'perp')
