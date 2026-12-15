import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from unittest import TestCase
from funding_income import convert
from funding_attribution import attribute


first = dict(symbol='X',asset='USDT',incomeType='FUNDING_FEE',tranId=7,tradeId='91',
             income='-.000000001',time=100,seq=1,exchange_rank=1)
second = dict(first,tranId=91,income='.000000001')
proof = dict(account='a',symbol='X',scope='FUNDING_FEE',complete=True,
             covered_from_ms=0,covered_through_ms=200,tran_ids=['7',91])


def read(pages,coverage=None):
    return convert('a','X',iter(pages),start_ms=90,end_ms=110,coverage=coverage)


class Income(TestCase):
    def test_overlap(self):
        r=read([[second,first],[dict(first,tranId='7',tradeId=None),second]],proof)
        self.assertTrue(r['coverage']['complete'])
        rows=r['payments']
        self.assertEqual([p['id'] for p in rows],['funding:FUNDING_FEE:7','funding:FUNDING_FEE:91'])
        self.assertTrue(all('exchange_rank' not in p and 'seq' not in p for p in rows))
        a=attribute('a','X',{'A':2,'B':1},[],rows)
        self.assertTrue(a['all_attributed'])
        self.assertEqual([x['A'] for x in a['allocations'].values()],['-0.000000001','0.000000001'])
        fill=dict(account='a',symbol='X',time=100,owner='A',qty=-1,id='91',exchange_rank=2)
        b=attribute('a','X',{'A':2,'B':1},[fill],rows)
        self.assertFalse(b['all_attributed'])
        self.assertEqual(len(b['unattributed']),2)

    def test_partial(self):
        for c in (None,dict(proof,account='b'),dict(proof,symbol='Y'),dict(proof,scope='COMMISSION'),
                  dict(proof,covered_through_ms=109),dict(proof,covered_from_ms=91),
                  dict(proof,complete=False),dict(proof,tran_ids=None),proof):
            r=read([[first]],c)
            self.assertFalse(r['coverage']['complete'])
            self.assertTrue(attribute('a','X',{'A':1},[],r['payments'])['all_attributed'])
        self.assertEqual(r['coverage']['missing'],['91'])
        self.assertEqual(read([[first,second]],dict(proof,tran_ids=[7]))['coverage']['extra'],['91'])
        self.assertFalse(read([[]])['coverage']['complete'])
        self.assertTrue(read([[]],dict(proof,tran_ids=[]))['coverage']['complete'])

    def test_bad_rows(self):
        for changes in (dict(income='.1'),dict(time=101),dict(tranId=None),dict(tranId=True),
                        dict(asset='USDC'),dict(incomeType='COMMISSION'),dict(symbol='Y'),
                        dict(time=111),dict(income='NaN'),dict(income=0.1)):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                read([[first],[dict(first,**changes)]])
