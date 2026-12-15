import json
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from fl2.portfolio import Portfolio
from pathlib import Path
from runpy import run_path

compare = run_path(str(Path(__file__).parents[1] / 'tools' / 'usdm_audit.py'))['compare']


class Compare(TestCase):
    def setUp(self):
        self.known = dict(symbol='X',clientOrderId='X-60',orderId=1,side='BUY',origQty='.003')
        self.snapshot = dict(self.known,status='PARTIALLY_FILLED',positionSide='BOTH',executedQty='.002',cumQuote='200')
        self.rows = [dict(symbol='X',orderId=1,id=k,side='BUY',positionSide='BOTH',qty='.001',
                          price='100000',quoteQty='100',time=t*1000,commission='.05',commissionAsset='USDT')
                     for k,t in [(7,120),(105,180)]]
        self.events = [dict(kind='decision',orders={'X-60':dict(symbol='X',qty=3)}),
                       dict(kind='accept',oid='X-60',remote=1)] + [
            dict(kind='fill',oid='X-60',symbol='X',fid=f'X:{k}',qty=1,price='100000',fee='.05',executed_at=t)
            for k,t in [(7,120),(105,180)]]

    def check(self, **changes):
        options=dict(lot_size='.001',fee_asset='USDT',local_time_unit='s',trade_time_unit='ms')
        return compare(self.known,self.snapshot,lambda *a,**kw:self.rows,self.events,**dict(options,**changes))

    def test_equal_totals(self):
        self.assertTrue(self.check()['matched'])
        self.events[2]['fee']='.04'
        self.events[3]['fee']='.06'
        r=self.check()
        self.assertTrue(r['venue']['matched'])
        self.assertFalse(r['matched'])
        self.assertEqual(r['differences'],{'X:7':['fee'],'X:105':['fee']})
        self.events[2].update(oid='Y-60',fee='.05')
        self.assertEqual(self.check()['differences']['X:7'],['oid'])

    def test_missing_mapping(self):
        for key in ('lot_size','fee_asset','local_time_unit','trade_time_unit'):
            self.assertFalse(self.check(**{key:None})['matched'])
        self.events[2]['fid']='X:19'
        result=self.check()
        self.assertEqual(result['missing_local'],['X:7'])
        self.assertEqual(result['extra_local'],['X:19'])
        self.events.pop(1)
        self.assertIn('missing local',self.check()['reason'])

    def test_sell_and_venue_conflict(self):
        self.known['side']=self.snapshot['side']='SELL'
        self.events[0]['orders']['X-60']['qty']=-3
        for row,fill in zip(self.rows,self.events[2:]):
            row['side']='SELL'
            fill['qty']=-1
        self.assertTrue(self.check()['matched'])
        self.rows.append(dict(self.rows[0],id=105,commission='.01'))
        self.assertFalse(self.check()['venue']['matched'])

    def test_journal(self):
        with TemporaryDirectory() as root:
            with Portfolio(root,'perp') as p:
                v=p.venue
                send=v.send
                def lost(*args):
                    send(*args)
                    raise ConnectionError
                ticks={'X':dict(price=100000,volume=1,tradable=True)}
                with patch.object(v,'send',lost),self.assertRaises(ConnectionError):
                    p.minute(60,ticks,{'X':{'A':3}})
                v.trade(120,ticks)
                v.trade(180,ticks)
                for i,r in enumerate(self.rows,1):r['id']=i
                def read(p):
                    self.events=[json.loads(row[0]) for row in p.db.execute('SELECT body FROM events ORDER BY seq')]
                    before=p.dump(),p.db.total_changes,p.venue.db.total_changes
                    result=self.check()
                    self.assertEqual(before,(p.dump(),p.db.total_changes,p.venue.db.total_changes))
                    return result
                self.assertFalse(read(p)['matched'])
                self.assertEqual(p.account.pending['X-60']['status'],'UNKNOWN')
                self.assertGreater(p.account.reserved,0)
                p.checkpoint()
            with Portfolio(root,'perp') as p:
                self.assertFalse(read(p)['matched'])
                self.assertEqual(p.account.pending['X-60']['status'],'UNKNOWN')
                p.reconcile(240)
                self.assertTrue(read(p)['matched'])
