"""Synthetic Alpaca order isolation using the public comparison entry point."""
from pathlib import Path
from runpy import run_path
from unittest import TestCase

compare = run_path(str(Path(__file__).parents[1] / 'tools' / 'alpaca_audit.py'))['compare']


class Interleaved(TestCase):
    def setUp(self):
        self.orders = {k: dict(id='remote-'+k, client_order_id='client-'+k, symbol='X',
                               side='buy', qty='3') for k in 'AB'}
        self.events = [dict(kind='decision', orders={o['client_order_id']:dict(symbol='X',qty=3)
                                                     for o in self.orders.values()})]
        self.events.extend(dict(kind='accept',oid=o['client_order_id'],remote=o['id'])
                           for o in self.orders.values())
        self.rows = []
        for n,(k,key) in enumerate(zip('ABBABA',['z/1','a:2','q:3','t/4','y:5','b/6']),1):
            o=self.orders[k]
            self.rows.append(dict(id=key,order_id=o['id'],activity_type='FILL',symbol='X',
                                  side='buy',qty='1',price='100',
                                  transaction_time=f'1970-01-01T01:02:00.{n:09d}+01:00'))
            self.events.append(dict(kind='fill',oid=o['client_order_id'],fid=key,symbol='X',
                                    qty=1,price='100',executed_at=120000000000+n))

    def check(self,k,account='alpha',previous=None,unit='ns'):
        o=self.orders[k]
        snap=dict(o,status='filled',filled_qty='3',filled_avg_price='100',
                  updated_at='2025-01-01T00:00:00.000000002Z')
        calls=[]
        def read(token,limit):
            calls.append(token)
            return {None:self.rows[:3],'q:3':self.rows[2:5],'y:5':self.rows[4:]}[token]
        result=compare(o,snap,read,self.events,venue_account=account,local_account=account,
                       fid_source='alpaca_activity_id',activity_time_unit='rfc3339',
                       local_time_unit=unit,limit=3,previous=previous)
        if result['venue']['execution']['matched']:
            self.assertEqual(calls,[None,'q:3','y:5'])
        return result

    def test_first_last_swap(self):
        for k in 'AB':
            self.assertTrue(self.check(k)['local']['matched'])
        self.rows[0]['order_id'],self.rows[4]['order_id']='remote-B','remote-A'
        self.rows[1]['order_id'],self.rows[-1]['order_id']='remote-A','remote-B'
        for k,extra,wrong in [('A',['b/6','z/1'],['a:2','y:5']),('B',['a:2','y:5'],['b/6','z/1'])]:
            r=self.check(k)
            self.assertTrue(r['venue']['execution']['matched'])
            self.assertEqual(r['local']['extra_local'],extra)
            self.assertEqual(r['local']['differences'],{key:['oid'] for key in wrong})

    def test_account_isolation(self):
        for account in ('alpha','beta'):
            for row in self.rows:row['account']=account
            for event in self.events:event['account']=account
            self.assertTrue(self.check('A',account)['local']['matched'])
        self.rows[-1]['account']='alpha'
        self.assertFalse(self.check('A','beta')['venue']['execution']['matched'])
        self.rows[-1]['account']='beta'
        self.events[-1]['account']='alpha'
        self.assertFalse(self.check('A','beta')['local']['matched'])

    def test_terminal_history(self):
        old=dict(self.orders['A'],status='canceled',filled_qty='2',filled_avg_price='100',
                 updated_at='2025-01-01T00:00:00.000000001Z')
        r=self.check('A',previous=old)
        self.assertTrue(r['local']['matched'])
        self.assertFalse(r['history']['matched'])
        old.update(status='filled',filled_qty='3',updated_at='2025-01-01T00:00:00.000000003Z')
        self.assertEqual(self.check('A',previous=old)['history']['reason'],'stale snapshot')
        old.update(updated_at='2025-01-01T00:00:00.000000001Z',filled_avg_price='99.9')
        self.assertEqual(self.check('A',previous=old)['history']['reason'],'unexplained average correction')

    def test_exact_time_and_corrections(self):
        self.rows[0]['price']='99';self.rows[-1]['price']='101'
        self.rows[-1]['transaction_time']='1970-01-01T00:02:00.000000007Z'
        r=self.check('A')
        self.assertEqual(r['local']['differences'],{'z/1':['price'],'b/6':['price','executed_at']})
        self.assertTrue(self.check('B')['local']['matched'])
        self.rows[-1]['transaction_time']='1970-01-01T00:02:00.0000000061Z'
        self.assertFalse(self.check('A')['local']['matched'])

    def test_overlap_conflict(self):
        self.rows[-1]=dict(self.rows[0],order_id='remote-B')
        for k in 'AB':
            r=self.check(k)
            self.assertFalse(r['venue']['execution']['matched'])
            self.assertIn('conflicting activity',r['venue']['execution']['reason'])
            self.assertFalse(r['local']['matched'])
