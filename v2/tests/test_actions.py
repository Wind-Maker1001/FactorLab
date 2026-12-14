import tempfile
import unittest
from decimal import Decimal as D
from fl2.portfolio import Portfolio
from fl2.history import fact, holding_returns


CASH = dict(id='D', asset='ABC', source='sim', currency='USD', rule='sim_record_close',
            basis='pre_split_share', type='cash', amount='1', announced_at=10, available_at=30,
            disclosed_at=30, cancelled=False, revision=1, record=120, effective=180, planned=300)
SPLIT = {k:v for k,v in CASH.items() if k not in ('amount','record','planned')}
SPLIT.update(type='split', id='S', new=2, old=1)


def tick(p, volume=1000, **kw):
    return {'ABC':dict(tradable=True, price=p, volume=volume, **kw)}


class ActionTest(unittest.TestCase):
    def setUp(self):
        self.root = self.enterContext(tempfile.TemporaryDirectory())
        self.p = self.enterContext(Portfolio(self.root, 'stock', 20000))
        self.a = self.p.account
        self.p.minute(60,tick(100),{'ABC':{'a':60,'b':40}})

    def test_split_and_reverse(self):
        self.p.minute(120,tick(100),{})
        nav = self.a.snapshot()['nav']
        self.p.minute(180,tick(50),{},actions=[SPLIT])
        self.assertEqual(self.a.positions['ABC'], {'a':120,'b':80})
        self.assertEqual(self.a.cost['ABC']/200, 50)
        self.assertEqual(self.p.venue.position('ABC'),200)
        self.assertEqual(self.a.snapshot()['nav'], nav)
        self.p.minute(240,tick(100),{},actions=[dict(SPLIT,id='reverse',effective=240,new=1,old=2)])
        self.assertEqual(self.a.position('ABC'),100)
        self.assertEqual(self.a.cost['ABC']/100,100)

    def test_receivable_and_sale(self):
        self.p.minute(120,tick(100),{})
        cash = self.a.cash
        self.p.minute(180,tick(99),{'ABC':{'a':0,'b':0}},actions=[CASH])
        self.assertEqual(self.a.receivable,100)
        self.assertEqual(self.a.available+self.a.reserved,cash)
        self.assertEqual(D(self.a.snapshot()['nav']),cash+10000)
        self.p.minute(240,tick(99),{})
        self.assertEqual(self.a.position('ABC'),0)
        self.p.minute(300,tick(99),{})
        self.assertEqual(self.a.receivable,100)
        nav, flows = D(self.a.snapshot()['nav']), self.a.flows.copy()
        payment = dict(CASH, revision=2, paid_at=360, paid='1', available_at=360)
        self.p.minute(360,tick(99),{},actions=[payment])
        self.assertEqual(D(self.a.snapshot()['nav']),nav)
        self.assertEqual(self.a.cash,nav)
        self.assertEqual(self.a.flows,{'a':flows['a']+60,'b':flows['b']+40})
        self.p.checkpoint()
        self.p.close()
        with Portfolio(self.root,'stock') as p:
            p.minute(420,tick(99),{},actions=[payment])
            self.assertEqual(p.account.cash,nav)
            p.minute(480,tick(99),{},actions=[dict(payment,revision=3,amount='1.2')])
            self.assertEqual(p.account.receivable,20)
            p.minute(540,tick(99),{},actions=[dict(payment,revision=4,cancelled=True,paid='0',paid_at=540,available_at=540)])
            self.assertEqual(p.account.receivable,0)
            self.assertEqual(p.account.cash,nav-100)

    def test_late_disclosure_and_partial(self):
        self.p.minute(120,tick(100,50),{})
        self.p.minute(180,tick(99),{})
        self.assertEqual(self.a.position('ABC'),100)
        event = dict(CASH,disclosed_at=300)
        self.p.minute(240,tick(99),{},actions=[event])
        self.assertEqual(self.a.receivable,0)
        self.p.minute(300,tick(99),{},actions=[event])
        self.assertEqual(self.a.actions['D']['owners'],{'a':30,'b':20})
        self.assertEqual(self.a.receivable,50)

    def test_rejection_atomic(self):
        self.p.minute(120,tick(100),{'ABC':{'a':0}})
        before = self.a.snapshot()
        for event in [SPLIT,dict(CASH,currency='EUR')]:
            with self.assertRaises(ValueError):
                self.p.minute(180,tick(50),{},actions=[CASH,event])
            self.assertEqual(self.a.snapshot(),before)
            self.assertEqual(self.p.venue.time,120)
        self.p.cancel('ABC-120',120)
        with self.assertRaisesRegex(ValueError,'fractional'):
            self.p.minute(180,tick(300),{},actions=[CASH,dict(SPLIT,new=1,old=3)])
        self.assertEqual(self.a.receivable,0)
        with self.assertRaisesRegex(ValueError,'legacy'):
            self.p.minute(180,tick(99,dividend=1),{},actions=[CASH])

    def test_same_day_wealth(self):
        self.p.minute(120,tick(100),{})
        initial_cash = self.a.cash
        grid = [120,180,240,300]
        facts = []
        payment = dict(CASH,revision=2,available_at=300,paid_at=300,paid='1')
        wealth = [10000,10000,10300,10500]
        for i,(t,price) in enumerate(zip(grid,[100,49.5,51,52])):
            facts.extend([fact('ABC',t,'close',price,t),fact('ABC',t,'session','open',t)])
            if i:
                self.p.minute(t,tick(price),{},actions=[SPLIT,CASH,payment])
            self.assertEqual(D(self.a.snapshot()['nav']),initial_cash+wealth[i])
            self.assertEqual(self.a.available,initial_cash+(100 if i==3 else 0))
        snap = dict(meta=dict(source='sim',version='v',currency='USD',fields=['close','session'],
                              actions_complete_through=300,actions_available_at=30),facts=facts,
                    actions=[CASH,SPLIT,payment,dict(CASH,revision=3,amount='5',available_at=400)])
        def series():
            return holding_returns(snap,asset='ABC',version='v',grid=grid,cutoff=300)['rows']
        rows = series()
        self.assertEqual([r['return'] for r in rows[:3]],[-.505,-.01,0.])
        for r,a,b in zip(rows[2::3],wealth,wealth[1:]):
            self.assertAlmostEqual(r['return'],b/a-1)
        snap['actions'].append(dict(payment,amount='2'))
        with self.assertRaisesRegex(ValueError,'conflicting'):
            series()

    def test_late_pre_split_record(self):
        self.p.minute(120,tick(100),{})
        self.p.minute(180,tick(50),{},actions=[SPLIT])
        self.p.minute(240,tick(50),{},actions=[dict(CASH,disclosed_at=240)])
        self.assertEqual(self.a.receivable,100)
        self.assertEqual(self.a.position('ABC'),200)

    def test_ex_date_buyer_and_conflict(self):
        self.p.minute(120,tick(100,0),{})
        self.p.minute(180,tick(99),{},actions=[CASH])
        self.assertEqual(self.a.position('ABC'),100)
        self.assertEqual(self.a.receivable,0)
        with self.assertRaisesRegex(ValueError,'conflicting'):
            self.p.minute(240,tick(99),{},actions=[dict(CASH,amount='2')])
        self.assertEqual(self.p.venue.time,180)
