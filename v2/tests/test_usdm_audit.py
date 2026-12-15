from pathlib import Path
from runpy import run_path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fl2.portfolio import Portfolio

audit = run_path(str(Path(__file__).parents[1] / 'tools' / 'usdm_audit.py'))['audit']


class Audit(TestCase):
    def setUp(self):
        self.known = dict(symbol='X', clientOrderId='X-60', orderId=1, side='BUY', origQty='.004')
        self.snapshot = dict(self.known, status='PARTIALLY_FILLED', positionSide='BOTH',
                             executedQty='.003', cumQuote='300')
        self.rows = [dict(id=i, orderId=1, symbol='X', side='BUY', positionSide='BOTH',
                          qty='.001', price='100000', quoteQty='100', time=120+60*j,
                          commission='.05', commissionAsset='USDT') for j,i in enumerate((7,31,105))]

    def check(self, pages, snapshot=None, **options):
        calls = []
        def read(symbol, *, from_id, limit):
            self.assertEqual(symbol,'X')
            calls.append(from_id)
            return pages[len(calls)-1]
        result = audit(self.known,snapshot or self.snapshot,read,limit=2,**options)
        if not result['matched']:
            self.assertIsNone(result['commission_usdt'])
        return result,calls

    def test_overlap(self):
        a,b,c = self.rows
        result,calls = self.check([[a,b],[dict(b,commission='0.050',received_at=555),c],[]])
        self.assertEqual(calls,[0,32,106])
        self.assertTrue(result['matched'])
        self.assertEqual((result['trades'],result['commission_usdt']),(3,'0.15'))
        self.assertEqual(result['executed_qty'],'0.003')
        other = dict(a,orderId=8,id=19)
        self.assertTrue(self.check([[a,other],[b,c],[]])[0]['matched'])

    def test_incomplete(self):
        a,b,c = self.rows
        for pages,reason in [([[a]],'executedQty'),([[a,c],[]],'executedQty'),
                             ([[a,b],[a,b]],'advance'),([[a,b],[b]],'advance'),
                             ([[b,a]],'unordered'),([[a,b],[dict(b,commission='.06'),c]],'conflicting'),
                             ([[a,b],[dict(b,orderId=9),c]],'conflicting'),
                             ([[a,b],[dict(b,id=11),c]],'cursor')]:
            with self.subTest(reason=reason):
                self.assertIn(reason,self.check(pages)[0]['reason'])
        self.assertIn('limit',self.check([[a,b]],max_pages=1)[0]['reason'])

    def test_fees_and_economics(self):
        a,b,c = self.rows
        for field,value in [('commission',None),('commission','NaN'),('commissionAsset','BNB'),
                            ('commissionAsset',None),('symbol','Y'),('side','SELL'),('positionSide','SHORT'),
                            ('quoteQty','99'),('qty','-.001'),('price','100001'),('id',True)]:
            with self.subTest(field=field):
                row = dict(c, **{field:value})
                if value is None:
                    del row[field]
                self.assertFalse(self.check([[a,b],[row]])[0]['matched'])
        self.assertEqual(self.check([[a,b],[dict(c,commission='0')]])[0]['commission_usdt'],'0.10')

    def test_missing_snapshot_and_precision(self):
        self.assertFalse(audit(self.known,None,None)['matched'])
        a,b,c = self.rows
        result,_ = self.check([[a,b],[dict(c,commission='1e-100')]])
        self.assertIn('decimal',result['reason'])

    def test_snapshot(self):
        for key,value in dict(clientOrderId='other',symbol='Y',orderId=True,side='SELL',origQty='.005',
                              executedQty='.002',cumQuote='299',status='FILLED',positionSide='LONG').items():
            with self.subTest(key=key):
                self.assertFalse(self.check([self.rows[:2],self.rows[2:]],dict(self.snapshot,**{key:value}))[0]['matched'])
        self.assertTrue(self.check([[]],dict(self.snapshot,status='NEW',executedQty='0',cumQuote='0'))[0]['matched'])

    def test_restart_unknown(self):
        with TemporaryDirectory() as root:
            ticks = {'X':dict(price=100000,volume=1,tradable=True)}
            with Portfolio(root,'perp') as p:
                send = p.venue.send
                def lost(*args):
                    send(*args)
                    raise ConnectionError
                with patch.object(p.venue,'send',lost), self.assertRaises(ConnectionError):
                    p.minute(60,ticks,{'X':{'A':4}})
                p.venue.online = False
                for stamp in (120,180,240):
                    p.venue.trade(stamp,ticks)
                p.checkpoint()
                before = p.dump()
            for interrupt in (True,False):
                with Portfolio(root,'perp') as p:
                    protocol = p.venue.protocol
                    snapshot = dict(self.snapshot,**protocol.query('X','X-60'))
                    def read(symbol, *, from_id, limit):
                        if interrupt and from_id:
                            raise ConnectionError
                        rows = protocol.history(symbol,from_id,limit)
                        return [dict(self.rows[r['id']-1],**r) for r in rows]
                    changes = p.db.total_changes, p.venue.db.total_changes
                    with patch.object(p.venue,'send') as submit:
                        if interrupt:
                            with self.assertRaises(ConnectionError):
                                audit(self.known,snapshot,read,limit=2)
                        else:
                            result = audit(self.known,snapshot,read,limit=2)
                            self.assertTrue(result['matched'])
                            self.assertEqual(result['commission_usdt'],'0.15')
                        submit.assert_not_called()
                    self.assertEqual(changes,(p.db.total_changes,p.venue.db.total_changes))
                    self.assertEqual(p.dump(),before)
                    self.assertEqual(p.account.pending['X-60']['status'],'UNKNOWN')
                    self.assertGreater(p.account.reserved,0)
