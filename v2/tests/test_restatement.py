from decimal import Decimal as D
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fl2 import actions
from fl2.history import fact, holding_returns
from fl2.portfolio import Portfolio


BASE = dict(asset='ABC', source='audit', currency='USD', rule='sim_record_close', basis='pre_split_share',
            announced_at=30, disclosed_at=30, cancelled=False, revision=1)
S = dict(BASE, id='S', type='split', new=2, old=1, effective=180, available_at=360)
C = dict(BASE, id='D', type='cash', amount='1', record=240, effective=300, planned=420, available_at=300)
PAY = dict(C, revision=2, paid='1', paid_at=330, available_at=330)


def minute(book, t, *events, price=49, targets=None):
    return book.minute(t, {'ABC':dict(tradable=True, price=price, volume=1000)}, targets or {}, actions=events)


class RestatementTest(unittest.TestCase):
    def book(self, split=None):
        root = self.enterContext(TemporaryDirectory())
        book = self.enterContext(Portfolio(root,'stock',20000))
        minute(book,60,price=100,targets={'ABC':{'a':61,'b':39}})
        minute(book,120,price=100)
        minute(book,180,*([split] if split else []),price=50)
        minute(book,240,price=50)
        return book

    def check(self, book, shares, entitled, paid, due, price=49):
        pool = book.account
        self.assertEqual(book.venue.position('ABC'),shares)
        self.assertEqual(pool.position('ABC'),shares)
        self.assertEqual(pool.actions['D']['owners'],{'a':61*entitled//100,'b':39*entitled//100})
        self.assertEqual(pool.cash,9995+paid)
        self.assertEqual(pool.available,9995+paid)
        self.assertEqual(pool.receivable,due)
        self.assertEqual(D(pool.snapshot()['nav']),9995+paid+due+shares*price)

    def test_order(self):
        for timely,first,second,third in [(True,[C],[],[]),(False,[C],[S],[]),
                                          (False,[],[S],[C]),(False,[],[S,C],[]),(False,[],[C,S],[])]:
            p = self.book(dict(S,available_at=180) if timely else None)
            minute(p,300,*first)
            if not timely and first:
                self.check(p,100,100,0,100)
            minute(p,360,*second)
            minute(p,420,*third)
            self.check(p,200,200,0,200)
            with patch.object(actions,'_record',side_effect=AssertionError('unexpected replay')):
                minute(p,480,S if not timely else dict(S,available_at=180),C)
                minute(p,540)
            self.check(p,200,200,0,200)

    def test_payment_and_checkpoint(self):
        p = self.book()
        minute(p,300,C)
        minute(p,330,PAY)
        self.check(p,100,100,100,0)
        minute(p,360,S)
        self.check(p,200,200,100,100)
        self.assertEqual(p.account.actions['D']['settled'],{'a':'61.00','b':'39.00'})
        root = Path(p.db.execute('PRAGMA database_list').fetchone()[2]).parent
        p.checkpoint()
        p.close()
        with Portfolio(root,'stock') as p:
            minute(p,420,dict(PAY,revision=3,amount='1.25',available_at=420))
            self.check(p,200,200,100,150)
            new = dict(PAY,revision=4,amount='1.25',paid='1.25',paid_at=480,available_at=480)
            minute(p,480,new)
            self.check(p,200,200,250,0)
            minute(p,540,PAY)
            self.check(p,200,200,250,0)
            with self.assertRaisesRegex(ValueError,'conflicting cumulative'):
                minute(p,600,dict(new,revision=5,paid='2'))
            self.assertEqual(p.venue.time,540)
            minute(p,600,dict(new,revision=6,cancelled=True))
            self.check(p,200,200,250,-250)
            minute(p,660,dict(new,revision=7,cancelled=True,paid='0',paid_at=660,available_at=660))
            self.check(p,200,200,0,0)

    def test_ambiguous_first_receipt(self):
        p = self.book()
        minute(p,300,C)
        with self.assertRaisesRegex(ValueError,'ambiguous historical'):
            minute(p,360,S,PAY)
        self.assertEqual(p.venue.time,300)
        self.check(p,100,100,0,100)
        minute(p,360,S)
        with self.assertRaisesRegex(ValueError,'ambiguous historical'):
            minute(p,420,PAY)
        self.check(p,200,200,0,200)

    def test_revisions_and_reverse(self):
        p = self.book()
        minute(p,300,C)
        minute(p,360,S)
        minute(p,420,dict(S,revision=2,new=4,available_at=420))
        self.check(p,400,400,0,400)
        minute(p,480,S)
        self.check(p,400,400,0,400)
        minute(p,540,dict(S,revision=3,cancelled=True,available_at=540))
        self.check(p,100,100,0,100)
        minute(p,600,dict(S,revision=4,available_at=600))
        with patch.object(actions,'_record',side_effect=AssertionError('post-record split')):
            minute(p,660,dict(S,id='reverse',new=1,old=2,effective=660,available_at=660))
        self.check(p,100,200,0,200)

    def test_reject_later_fill(self):
        p = self.book()
        minute(p,300,C,targets={'ABC':{'a':59}})
        minute(p,330)
        before = p.account.snapshot()
        with self.assertRaisesRegex(ValueError,'across subsequent fills'):
            minute(p,360,dict(C,revision=2,amount='3'),S)
        self.assertEqual(p.account.snapshot(),before)
        self.assertEqual(p.venue.time,330)

    def test_fixed_edition(self):
        grid = [120,180,240,300]
        facts = [fact('ABC',t,k,v,t) for t,price in zip(grid,[100,50,50,49])
                 for k,v in [('session','open'),('close',price)]]
        snap = dict(facts=facts,actions=[S,C],meta=dict(source='sim',version='v',currency='USD',
                    fields=['session','close'],actions_complete_through=300,actions_available_at=30))
        for cutoff,wealth in [(359,[10000,5000,5000,5000]),(360,[10000]*4),(359,[10000,5000,5000,5000])]:
            result = holding_returns(snap,asset='ABC',version='v',grid=grid,cutoff=cutoff)
            self.assertEqual([r['return'] for r in result['rows'] if r['basis']=='total'],
                             [b/a-1 for a,b in zip(wealth,wealth[1:])])

    def test_chain_between_records(self):
        reverse = dict(S,id='R',new=1,old=2,effective=270)
        later = dict(C,id='later',record=300,effective=360)
        for chain in [(S,reverse),(reverse,S)]:
            p = self.book()
            minute(p,300,C)
            minute(p,360,later,*chain)
            self.check(p,100,200,0,300)
            self.assertEqual(p.account.actions['later']['owners'],{'a':61,'b':39})
            minute(p,420,*chain)
            self.check(p,100,200,0,300)

    def test_fractional_intermediate(self):
        p = self.book()
        minute(p,300,C)
        with self.assertRaisesRegex(ValueError,'fractional'):
            minute(p,360,dict(S,new=1,old=2),dict(S,id='R',effective=270))
        self.assertEqual(p.venue.time,300)
        self.check(p,100,100,0,100)
