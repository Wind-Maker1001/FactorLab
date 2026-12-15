from datetime import date
from pathlib import Path
from runpy import run_path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from fl2.portfolio import Portfolio

audit = run_path(str(Path(__file__).parents[1] / 'tools' / 'alpaca_audit.py'))['audit']


class StockAudit(TestCase):
    def setUp(self):
        self.known = dict(id='remote',client_order_id='X-180',symbol='X',side='sell',qty='4')
        self.snapshot = dict(self.known,status='partially_filled',filled_qty='3',filled_avg_price='100.0033')
        self.rows = [dict(activity_type='FILL',id=k,order_id='remote',symbol='X',side='sell',qty='1',
                          price=price,transaction_time=t) for k,price,t in zip(('z:8','a/3','k=7'),('100','100.01','100'),(240,300,360))]
        self.fees = [dict(activity_type='FEE',id='f1',order_id='remote',currency='USD',status='executed',net_amount='-.10'),
                     dict(activity_type='FEE',id='f2',fill_id='k=7',currency='USD',status='executed',net_amount='-.05')]
        self.coverage = dict(order_id='remote',complete=True,fee_ids=['f1','f2'])
        self.settled = {r['id']:dict(order_id='remote',fill_id=r['id'],status='settled',settlement_date='2025-01-21') for r in self.rows}

    def check(self, **changes):
        def pages(token,limit):
            return {None:self.rows[:2],'a/3':self.rows[1:],'k=7':[]}[token]
        options = dict(known=self.known,snapshot=self.snapshot,history=pages,limit=2,
                       fee_history=lambda token,limit: self.fees if token is None else [],fee_coverage=self.coverage,
                       trading_day=lambda t:date(2025,1,17),settlement_date={date(2025,1,17):date(2025,1,21)}.get,
                       settled=self.settled)
        return audit(**dict(options,**changes))

    def test_partial(self):
        r = self.check()
        self.assertTrue(all(v['matched'] for v in r.values()))
        self.assertEqual(r['execution']['amount_usd'],'300.01')
        self.assertEqual(r['fees']['total_usd'],'0.15')
        self.assertFalse(self.check(average_places=2)['execution']['matched'])
        self.rows[1]['price']='100.015'
        self.snapshot['filled_avg_price']='100.01'
        self.assertTrue(self.check(average_places=2)['execution']['matched'])
        self.snapshot['filled_avg_price']='100.00'
        r=self.check(average_places=2)
        self.assertFalse(r['execution']['matched'])
        self.assertTrue(r['fees']['matched'] and r['settlement']['matched'])

    def test_tokens_and_conflicts(self):
        a,b,c=self.rows
        for second in ([a,b],[b],[dict(b,price='101'),c],[dict(b,order_id='wrong'),c]):
            r=self.check(history=lambda token,limit: [a,b] if token is None else second)
            self.assertFalse(r['execution']['matched'])
        self.assertFalse(self.check(history=lambda token,limit:[a])['settlement']['matched'])
        self.assertFalse(self.check(max_pages=1)['execution']['matched'])
        self.assertFalse(self.check(snapshot=dict(self.snapshot,client_order_id='Y'))['execution']['matched'])

    def test_independent_fees(self):
        a,b=self.fees
        for bad in (dict(b,fill_id=None,symbol='X'),dict(b,currency='EUR'),dict(b,status='pending'),dict(b,order_id='foreign')):
            self.fees=[a,bad]
            r=self.check()
            self.assertTrue(r['execution']['matched'] and r['settlement']['matched'])
            self.assertFalse(r['fees']['matched'])
        self.fees=[a,b]
        self.assertFalse(self.check(fee_coverage=None)['fees']['matched'])
        self.assertFalse(self.check(fee_history=lambda token,limit:[a,b] if not token else [dict(a,net_amount='-.11')])['fees']['matched'])
        self.fees=[]
        self.assertFalse(self.check()['fees']['matched'])
        self.assertTrue(self.check(fee_coverage=dict(self.coverage,fee_ids=[]))['fees']['matched'])

    def test_empty_settlement_scope(self):
        self.fees=[]
        options=dict(history=lambda **kw:[],fee_coverage=dict(self.coverage,fee_ids=[]),settled={})
        for status in ('new','canceled'):
            with self.subTest(status=status):
                snapshot=dict(self.known,status=status,filled_qty='0')
                r=self.check(snapshot=snapshot,**options)
                self.assertTrue(r['execution']['matched'] and r['fees']['matched'])
                self.assertEqual(r['settlement'],dict(matched=False,reason='not applicable: no fills',fills={}))
        r=self.check(**options)
        self.assertFalse(r['execution']['matched'])
        self.assertTrue(r['fees']['matched'])
        self.assertEqual(r['settlement'],dict(matched=False,reason='incomplete fill coverage',fills={}))

    def test_holiday_and_receipts(self):
        r=self.check(settled={})
        self.assertTrue(r['fees']['matched'] and r['execution']['matched'])
        self.assertFalse(r['settlement']['matched'])
        self.assertEqual(r['settlement']['fills']['a/3'],dict(expected='2025-01-21',actual=None,matched=False))
        self.assertFalse(self.check(settlement_date=lambda day:None)['settlement']['matched'])
        self.settled['a/3']['settlement_date']='2025-01-20'
        self.assertFalse(self.check()['settlement']['matched'])

    def test_restart(self):
        with TemporaryDirectory() as root:
            def ticks(n):return {'X':dict(price=100,volume=n,tradable=True,settle_at=900)}
            with Portfolio(root,'stock') as p:
                p.minute(60,ticks(4),{'X':{'A':4}})
                p.minute(120,ticks(4),{})
                send=p.venue.send
                def lost(*args):
                    send(*args)
                    raise ConnectionError
                with patch.object(p.venue,'send',lost),self.assertRaises(ConnectionError):
                    p.minute(180,ticks(4),{'X':{'A':0}})
                p.venue.online=False
                for stamp in (240,300,360):p.venue.trade(stamp,ticks(1))
                p.checkpoint()
                before=p.dump()
            for interrupted in (True,False):
                with Portfolio(root,'stock') as p:
                    protocol=p.venue.protocol
                    snapshot=protocol.query('X-180')
                    known=dict(self.known,id=snapshot['id'])
                    def read(token,limit):
                        if token and interrupted:raise ConnectionError
                        return protocol.history(token,limit)
                    def run():return audit(known,dict(known,**snapshot,filled_avg_price='100'),read,limit=2)
                    changes=(p.db.total_changes,p.venue.db.total_changes)
                    with patch.object(p.venue,'send') as submit:
                        if interrupted:
                            with self.assertRaises(ConnectionError):run()
                        else:
                            result=run()
                            self.assertTrue(result['execution']['matched'])
                            self.assertFalse(result['fees']['matched'] or result['settlement']['matched'])
                        submit.assert_not_called()
                    self.assertEqual((p.db.total_changes,p.venue.db.total_changes),changes)
                    self.assertEqual(before,p.dump())
                    self.assertEqual(p.account.pending['X-180']['status'],'UNKNOWN')
                    self.assertEqual(p.account.position('X'),4)
