import json
import test_funding_http as base
from test_funding_http import event
from fl2 import updates


class Reconcile(base.unittest.TestCase):
    setUp = base.Funding.setUp
    collect = base.Funding.collect
    rows = base.Funding.rows

    def test_overlap(self):
        a,b,c = event(12),event(40),event(99)
        v = self.collect([a,b],[b,c],[c],limit=2)
        self.assertEqual(self.calls,[10,40,99])
        self.assertEqual(len(self.rows(v)),9)
        self.assertEqual(self.collect([a,b],[b,c],[c],limit=2),v)
        self.assertEqual(len(updates.verify_responses(self.root,'usdm',v)),3)

    def test_distinct_types_not_merged(self):
        with self.assertRaisesRegex(ValueError,'ambiguous settlement type'):
            self.collect([event(20,rateType='Regular'),event(20,rateType='Special')])
        self.assertFalse((self.root/'current.json').exists())
        with self.assertRaisesRegex(ValueError,'cannot advance'):
            self.collect([event(10),event(10)],limit=2)

    def test_late_cross_asset_disconnect(self):
        a,b = event(12),event(99)
        with self.assertRaises(ConnectionError):
            self.collect([a],ConnectionError())
        first = json.loads((self.root/'current.json').read_bytes())['receipt']['version']
        other = self.collect([event(99,'ALT')],asset='ALT')
        resumed = self.collect([a],[b])
        late = self.collect([a,event(33),b])
        self.assertEqual(self.calls,[10,13,10,10,13,10])
        self.assertEqual([len(self.rows(v)) for v in (first,other,resumed,late)],[3,3,6,9])
        self.assertEqual(self.rows(other,'ALT'),self.rows(late,'ALT'))
        self.assertEqual(len(updates.verify_responses(self.root,'usdm',late)),4)
