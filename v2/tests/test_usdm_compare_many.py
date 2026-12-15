from copy import deepcopy
from unittest import TestCase

from pathlib import Path
from runpy import run_path

_tool = run_path(str(Path(__file__).parents[1] / 'tools' / 'usdm_audit.py'))
compare = _tool['compare']
compare_many = _tool['compare_many']


class Once:
    def __init__(self, rows):
        self.rows = rows
        self.scans = self.reads = 0

    def __iter__(self):
        self.scans += 1
        if self.scans > 1:
            raise AssertionError('journal rescanned')
        for row in self.rows:
            self.reads += 1
            yield row


class Batch(TestCase):
    def setUp(self):
        trades = []
        def history(symbol, *, from_id, limit):
            return [t for t in trades if t['symbol'] == symbol and t['id'] >= from_id][:limit]
        orders = {}
        self.events = [dict(kind='decision', orders=orders)]
        self.items = []
        for i, (oid, symbol, tid) in enumerate([('a','X',7), ('b','X',9), ('c','Y',7)], 1):
            known = dict(symbol=symbol, clientOrderId=oid, orderId=i, side='BUY', origQty='.001')
            snapshot = dict(known, status='FILLED', positionSide='BOTH', executedQty='.001', cumQuote='100')
            self.items.append(dict(known=known, snapshot=snapshot, history=history, limit=1,
                                   lot_size='.001', fee_asset='USDT', local_time_unit='s', trade_time_unit='ms'))
            trades.append(dict(symbol=symbol, orderId=i, id=tid, side='BUY', positionSide='BOTH',
                               qty='.001', price='100000', quoteQty='100', time=120000,
                               commission='.05', commissionAsset='USDT'))
            orders[oid] = dict(symbol=symbol, qty=1)
            self.events.extend([dict(kind='accept', oid=oid, remote=i),
                                dict(kind='fill', oid=oid, symbol=symbol, fid=f'{symbol}:{tid}',
                                     qty=1, price='100000', fee='.05', executed_at=120)])
        self.events.extend(dict(kind='decision', orders={}) for _ in range(50))

    def check(self):
        before = deepcopy((self.items, self.events))
        journal = Once(self.events)
        result = compare_many(iter(self.items), journal)
        self.assertEqual((journal.scans, journal.reads), (1, len(self.events)))
        self.assertEqual(result, [compare(events=iter(self.events), **item) for item in self.items])
        self.assertEqual(before, (self.items, self.events))
        return result

    def test_once_and_repeated_requests(self):
        self.items.append(self.items[0])
        self.assertTrue(all(r['matched'] for r in self.check()))
        self.events[2]['oid'] = 'b'
        a, b, c, again = self.check()
        self.assertEqual(a, again)
        self.assertEqual(a['differences'], {'X:7':['oid']})
        self.assertEqual(b['extra_local'], ['X:7'])
        self.assertTrue(c['matched'])

    def test_outside_duplicate_and_order(self):
        self.events.append(dict(self.events[2], oid='outside'))
        self.events.append(dict(kind='accept', oid='a', remote=888))
        self.assertEqual(self.check()[0]['reason'], 'duplicate journal fill X:7')
        self.events[-1], self.events[-2] = self.events[-2], self.events[-1]
        self.assertEqual(self.check()[0]['reason'], 'remote order identity mismatch')

    def test_item_failure_isolation(self):
        self.items[0]['snapshot']['cumQuote'] = '99'
        self.items[1]['lot_size'] = '0'
        a, b, c = self.check()
        self.assertFalse(a['venue']['matched'])
        self.assertEqual(b['reason'], 'positive lot_size required')
        self.assertTrue(c['matched'])
        self.events[6]['fee'] = '.04'
        self.assertEqual(self.check()[2]['differences'], {'Y:7':['fee']})

    def test_incomplete_source(self):
        def broken():
            yield from self.events
            raise OSError('truncated')
        with self.assertRaisesRegex(OSError, 'truncated'):
            compare_many(self.items, broken())
        self.assertEqual(compare_many([], broken()), [])
