from copy import deepcopy
from decimal import Decimal as D
from unittest import TestCase

from fl2.ledger import Pool
from fl2.preflight import preflight


class Preflight(TestCase):
    def setUp(self):
        self.pool = Pool('perp', '100')
        self.now = 1767225600
        self.rules = dict(symbol='X', source_version='new', observed_at=self.now,
                                     order_types=('LIMIT',), notional_coefficient=None, filters={
            'LOT_SIZE': dict(minQty='.002', maxQty='.006', stepSize='.002'),
            'PRICE_FILTER': dict(minPrice='9999.5', maxPrice='10000.5', tickSize='.5'),
            'MIN_NOTIONAL': dict(notional='20')})

    def check(self, qty=2, price='10000', age=0, **kwargs):
        return preflight(self.pool, 'A', 'X', qty, price, now=self.now + age,
                         rules=self.rules, max_age_seconds=300, **kwargs)

    def test_edges(self):
        for qty, price, reason in [(1, '10000', 'QUANTITY_FILTER'), (3, '10000', 'QUANTITY_FILTER'),
                                   (8, '10000', 'QUANTITY_FILTER'), (2, '10000', None),
                                   (6, '9999.5', None), (6, '10000.5', None),
                                   (4, '9999', 'PRICE_FILTER'), (4, '10001', 'PRICE_FILTER'),
                                   (4, '10000.1', 'PRICE_FILTER'), (2, '9999.5', 'MIN_NOTIONAL')]:
            with self.subTest(qty=qty, price=price):
                self.assertEqual(self.check(qty, price)['reason'], reason)
        self.pool.positions['X'] = {'A': 2}
        self.assertIsNone(self.check(-2, '9999.5')['reason'])

    def test_snapshot(self):
        self.assertIsNone(self.check(age=300)['reason'])
        for age in (-1, 301):
            self.assertEqual(self.check(age=age)['reason'], 'STALE_RULES')
        for name, kind in [('LOT_SIZE', 'QUANTITY'), ('PRICE_FILTER', 'PRICE'), ('MIN_NOTIONAL', 'NOTIONAL')]:
            saved = self.rules['filters'].pop(name)
            self.assertEqual(self.check()['reason'], 'UNKNOWN_' + kind + '_RULE')
            self.rules['filters'][name] = saved
        self.rules['symbol'] = 'Y'
        self.assertEqual(self.check()['reason'], 'INSTRUMENT_MISMATCH')
        self.rules = None
        self.assertEqual(self.check()['reason'], 'UNKNOWN_RULES')

    def test_replacement(self):
        old, _ = self.pool.independent('A', 'X', 3, D('10000.1'), D('100'), 'GTC', None, 900, [])
        self.pool.pending['original'] = old
        for state in ('READY', 'UNKNOWN', 'LIVE'):
            old.update(status=state)
            before = deepcopy(old)
            result = self.check(4, '10000.1', replacing='original')
            self.assertEqual(result['reason'], 'PRICE_FILTER')
            self.assertEqual(result['original_order_reserved'], D('10.05'))
            self.assertEqual(old, before)
        old.update(qty=1, filled=2, owners={'A': 1})
        before = deepcopy(self.pool.pending)
        result = self.check(replacing='original')
        self.assertEqual(result['original_order_reserved'], D('3.35'))
        self.assertEqual(result['proposed_reserved'], D('6.70'))
        self.pool.cash = D('10.04')
        self.assertEqual(self.check(replacing='original')['reason'], 'funds')
        self.assertEqual(self.pool.pending, before)

    def test_shared_commitment(self):
        old, _ = self.pool.independent('A', 'X', 5, D('10000.1'), D('100'), 'GTC', None, 900, [])
        old.update(status='LIVE', owners={'A': 2, 'B': 3})
        self.pool.pending['shared'] = old
        before = deepcopy(old)
        result = self.check(replacing='shared')
        self.assertIsNone(result['reason'])
        self.assertEqual(result['original_order_reserved'], D('16.75'))
        self.assertFalse(result['replacement_authorized'])
        self.assertEqual(result['released'], 0)
        self.pool.cash = D('23.44')
        self.assertEqual(self.check(replacing='shared')['reason'], 'funds')
        self.assertEqual(self.pool.pending, {'shared': before})

    def test_exact_seconds(self):
        with self.assertRaises(ValueError):
            self.check(age=300.25)
        for fraction in (0.25, -300.25):
            self.rules['observed_at'] = self.now + fraction
            self.assertEqual(self.check()['reason'], 'UNKNOWN_RULES')

    def test_reduce_only(self):
        self.assertEqual(self.check(-2, '9999.5')['reason'], 'sellable')
        self.pool.positions['X'] = {'A': 2}
        result = self.check(-2, '9999.5')
        self.assertTrue(result['reduce_only'])
        self.assertIsNone(result['reason'])
        del self.rules['filters']['MIN_NOTIONAL']
        self.assertEqual(self.check(-2, '9999.5')['reason'], 'UNKNOWN_NOTIONAL_RULE')
