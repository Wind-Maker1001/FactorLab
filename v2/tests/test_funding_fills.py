import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from unittest import TestCase
from funding_fills import prepare
from funding_attribution import attribute


class Fills(TestCase):
    def setUp(self):
        self.order=dict(symbol='X',qty=3,owners={'B':1,'A':2})
        self.events=[dict(kind='decision',orders={'X-60':self.order}),dict(kind='accept',oid='X-60',remote=1)]
        self.known=dict(symbol='X',clientOrderId='X-60',orderId=1,side='BUY',origQty='.003')
        self.snapshot=dict(self.known,status='FILLED',positionSide='BOTH',executedQty='.003',cumQuote='300')
        self.rows=[]
        for k,t in [(7,120),(105,180),(300,240)]:
            self.rows.append(dict(symbol='X',orderId=1,id=k,side='BUY',positionSide='BOTH',qty='.001',
                                  price='100000',quoteQty='100',time=t*1000,commission='.05',commissionAsset='USDT'))
            self.events.append(dict(kind='fill',oid='X-60',symbol='X',fid=f'X:{k}',qty=1,price='100000',fee='.05',executed_at=t))
        self.pages={0:self.rows[:2],106:self.rows[1:],301:[]}

    def run_audit(self,complete=True):
        def history(symbol,*,from_id,limit):return self.pages[from_id]
        return prepare('demo','X',self.events,[(self.known,self.snapshot,history)],start_ms=180000,end_ms=300000,
                       complete_from_flat=complete,lot_size='.001',fee_asset='USDT',local_time_unit='s',trade_time_unit='ms',limit=2)

    def test_partial(self):
        r=self.run_audit()
        self.assertTrue(r['ready'],r)
        self.assertEqual(r['opening'],{'A':'0.001'})
        self.assertEqual([(f['owner'],f['qty']) for f in r['fills']],[('A','0.001'),('B','0.001')])
        self.assertEqual(self.order['owners'],{'B':1,'A':2})
        payments=[dict(account='demo',symbol='X',time=t,id=str(t),asset='USDT',amount='-.03') for t in (180000,200000,250000)]
        a=attribute('demo','X',r['opening'],r['fills'],payments)
        self.assertEqual(a['unattributed'],{'180000':'ambiguous simultaneous fill'})
        self.assertEqual(a['allocations'],{'200000':{'A':'-0.03000000'},'250000':{'A':'-0.02000000','B':'-0.01000000'}})

    def test_owners(self):
        for weights in (None,{'A':3,'B':1},{'A':True,'B':2},{'':3}):
            self.order['owners']=weights
            r=self.run_audit()
            self.assertTrue(r['orders']['X-60']['matched'])
            self.assertFalse(r['ready'])
            self.assertNotIn('fills',r)
        self.assertFalse(self.run_audit(False)['ready'])

    def test_conflicts(self):
        self.pages[106][0]=dict(self.rows[1],commission='.06')
        self.assertFalse(self.run_audit()['ready'])
        self.pages[106][0]=self.rows[1]
        self.pages[301]=[dict(self.rows[2],id=401,orderId=2)]
        self.assertFalse(self.run_audit()['ready'])
        self.pages[301]=[]
        self.events.append(dict(self.events[0],orders={'X-60':dict(self.order,owners={'B':3})}))
        self.assertFalse(self.run_audit()['ready'])
