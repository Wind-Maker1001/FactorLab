import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from copy import deepcopy
from unittest import TestCase
from alpaca_audit import compare


class Compare(TestCase):
    def setUp(self):
        self.k=dict(id='uuid',client_order_id='X-60',symbol='X',side='buy',qty='3')
        self.old=dict(self.k,status='partially_filled',filled_qty='2',filled_avg_price='100',updated_at='2025-01-01T13:00:00Z')
        self.s=dict(self.old,status='canceled',updated_at='2025-01-01T13:01:00Z')
        self.rows=[dict(id=k,order_id='uuid',activity_type='FILL',symbol='X',side='buy',qty='1',price=px,
                        transaction_time=f'1970-01-01T00:0{n}:00.000000001Z') for n,k,px in [(2,'a','99'),(3,'b','101')]]
        self.events=[dict(kind='decision',orders={'X-60':dict(symbol='X',qty=3)}),dict(kind='accept',oid='X-60',remote='uuid')]+[
            dict(kind='fill',oid='X-60',fid=r['id'],symbol='X',qty=1,price=r['price'],executed_at=t*10**9+1) for t,r in zip([120,180],self.rows)]

    def run_compare(self,**kw):
        options=dict(venue_account='a',local_account='a',fid_source='alpaca_activity_id',local_time_unit='ns',activity_time_unit='rfc3339',previous=self.old)
        before=deepcopy(self.events)
        def page(token,limit):return self.rows
        r=compare(self.k,self.s,page,self.events,**dict(options,**kw))
        self.assertEqual(self.events,before)
        return r

    def test_overlap_cancel(self):
        calls=[]
        def pages(token,limit):
            calls.append(token)
            return {None:self.rows,'b':[self.rows[1],dict(self.rows[1],id='c',order_id='other')],'c':[]}[token]
        r=compare(self.k,self.s,pages,self.events,venue_account='a',local_account='a',fid_source='alpaca_activity_id',local_time_unit='ns',activity_time_unit='rfc3339',previous=self.old,limit=2)
        self.assertEqual(calls,[None,'b','c'])
        self.assertTrue(r['local']['matched'] and r['history']['matched'])
        self.assertTrue(self.run_compare(previous=self.s)['history']['matched'])
        self.assertFalse(self.run_compare()['venue']['settlement']['matched'])

    def test_corrected(self):
        self.rows[0]['price']='98';self.rows[1]['price']='102'
        r=self.run_compare()
        self.assertTrue(r['venue']['execution']['matched'])
        self.assertEqual(r['local']['differences'],{'a':['price'],'b':['price']})
        self.rows.append(dict(self.rows[0],price='99'))
        self.assertFalse(self.run_compare()['venue']['execution']['matched'])

    def test_missing_duplicate(self):
        self.events.pop()
        self.assertEqual(self.run_compare()['local']['missing_local'],['b'])
        self.events.append(dict(self.events[-1],fid='z'))
        self.assertEqual(self.run_compare()['local']['extra_local'],['z'])
        self.events.append(self.events[-1])
        self.assertIn('duplicate',self.run_compare()['local']['reason'])
        self.rows.pop()
        self.assertFalse(self.run_compare()['venue']['execution']['matched'])

    def test_regression(self):
        self.rows.pop();self.s.update(filled_qty='1',filled_avg_price='99')
        r=self.run_compare()
        self.assertTrue(r['venue']['execution']['matched'])
        self.assertEqual(r['history']['reason'],'cumulative fill regression')
        self.assertEqual(r['local']['extra_local'],['b'])
        self.s['updated_at']='2025-01-01T12:59:00Z'
        self.assertEqual(self.run_compare()['history']['reason'],'stale snapshot')

    def test_scope(self):
        for change in (dict(local_account='b'),dict(fid_source=None),dict(local_time_unit=None)):
            self.assertFalse(self.run_compare(**change)['local']['matched'])
        self.events[2]['executed_at']-=1
        self.assertEqual(self.run_compare()['local']['differences'],{'a':['executed_at']})
        self.events[1]['remote']='other'
        self.assertFalse(self.run_compare()['local']['matched'])
        self.rows[0]['account']='b'
        self.assertFalse(self.run_compare()['venue']['execution']['matched'])

    def test_sell(self):
        for x in [self.k,self.s,self.old,*self.rows]:x['side']='sell'
        self.events[0]['orders']['X-60']['qty']=-3
        for e in self.events[2:]:e['qty']=-1
        self.assertTrue(self.run_compare()['local']['matched'])
        self.events[-1].update(qty=1,oid='other')
        self.assertEqual(self.run_compare()['local']['differences'],{'b':['oid','qty']})
