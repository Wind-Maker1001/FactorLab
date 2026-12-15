import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

from funding_compare import Pool, compare


class FundingReplay(TestCase):
    def test_nested_orders_survive_partial_fill_and_failed_replay(self):
        order = dict(symbol='X', qty=4, filled=0, owners={'A':2,'B':2}, status='READY')
        events = [dict(kind='opening', cash='10000'),
                  dict(kind='decision', time=60, orders={'X-60':order},
                       states={'A':dict(version=1, state={'nested':[1]})}),
                  dict(kind='sending', oid='X-60'),
                  dict(kind='accept', oid='X-60', remote=1, accepted_at=61),
                  dict(kind='fill', oid='X-60', symbol='X', fid='X:1', qty=2,
                       price='100000', fee='.10', executed_at=120),
                  dict(kind='terminal', oid='X-60', cumulative=3),
                  dict(kind='funding', symbol='X', amount='.10', time=121, seq=5),
                  dict(kind='fill', oid='X-60', symbol='X', fid='X:2', qty=1,
                       price='100000', fee='.05', executed_at=122)]
        original = deepcopy(events)
        payment = dict(id='fee', time=121000, amount='-.10', asset='USDT', symbol='X', account='demo')
        def replay(rows):
            return compare('demo','X',rows,[],[payment],links={'fee':5},start_ms=60000,
                           end_ms=180000,local_time_unit='s',trade_time_unit='ms',complete_from_flat=True)
        expected = replay(deepcopy(events))
        self.assertTrue(expected['rows']['fee']['account_matched'])
        apply = Pool.apply
        def inspect(pool, event):
            apply(pool, event)
            if event['kind']=='decision':
                self.assertIs(event, events[1])
                self.assertIsNot(pool.pending['X-60'], order)
                self.assertIsNot(pool.pending['X-60']['owners'], order['owners'])
            if event['kind']=='terminal':
                self.assertEqual(pool.pending['X-60']['owners'], {'A':1,'B':1})
                self.assertEqual(pool.pending['X-60']['status'], 'AWAITING_FILLS')
        with patch.object(Pool,'apply',inspect):
            self.assertEqual(replay(events), expected)
            self.assertEqual(events, original)
            bad = events[:-1]+[dict(events[-1],qty=2)]
            before = deepcopy(bad)
            with self.assertRaisesRegex(ValueError,'fill exceeds terminal'):
                replay(bad)
            self.assertEqual(bad, before)
            self.assertEqual(replay(events), expected)
            self.assertEqual(events, original)
