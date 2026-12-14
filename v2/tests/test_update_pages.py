import json
from importlib.util import find_spec
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from fl2 import updates
from fl2.partitions import read
from fl2.updates import HOUR as H, page, update


A = 'BTCUSDT'
S = 1790805600000
T = S + 6*H
MONTHS = ['2026-09', '2026-10']
REQUEST = dict(asset=A, stream='bars_1h', start=S, end=S+4*H)
ROWS = [dict(open_time=S+i*H, close_time=S+(i+1)*H-1, open=100, high=120, low=90,
             close=100+i, volume=1, quote_volume=100, available_at=T-1) for i in range(4)]


def bars(rows, complete=True, request=REQUEST, received=T):
    return page(**request, records=rows, complete=complete, received_at=received)


class PageTest(unittest.TestCase):
    def test_flags_and_bounds(self):
        for flag in ['false', 0, 1, None]:
            with self.assertRaises(ValueError):
                bars(ROWS, flag)
        for rows in [[], ROWS, ROWS[::-1], [dict(ROWS[0], open_time=S+4*H)]]:
            with self.assertRaises(ValueError):
                bars(rows, False)
        self.assertIsNone(bars([])['next_request'])
        self.assertEqual(bars([ROWS[0]]*2, False)['next_request'], dict(REQUEST, start=S+H))
        with self.assertRaises(ValueError):
            bars([], request=dict(REQUEST, end=S))

    def test_settlement_key(self):
        rate = dict(funding_time=S+17, funding_rate='0.001', mark_price=100, rate_type='actual')
        request = dict(REQUEST, stream='funding')
        self.assertEqual(bars([rate], False, request)['next_request'], dict(request, start=S+18))
        with self.assertRaises(ValueError):
            bars([rate], False, dict(request, end=S+18))


@unittest.skipUnless(find_spec('pyarrow'), 'requires pyarrow')
class PublicationTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.pointer = self.root / 'current.json'
        self.short = bars(ROWS[:2], request=dict(REQUEST, end=S+2*H))
        self.first = self.put(None, self.short)
        self.version = self.first['version']
        self.overlap = bars(ROWS[:2], False, received=T+1)

    def put(self, parent, *batches):
        return update(self.root, 'usdm', parent, list(batches))

    def test_follow_receipt(self):
        with patch.object(updates, '_put', wraps=updates._put) as writes:
            receipt = self.put(self.version, self.overlap)
            self.assertEqual([call.args[0] for call in writes.call_args_list], [self.pointer])
        self.assertEqual((receipt['version'], receipt['writes']), (self.version, 0))
        self.assertEqual(receipt['pages'][0]['received_at'], T+1)
        cursor = receipt['pages'][0]['next_request']
        middle = self.put(self.version, bars(ROWS[2:3], False, cursor))
        last = bars(ROWS[3:], True, middle['pages'][0]['next_request'])
        with self.assertRaisesRegex(ValueError, 'stale parent'):
            self.put(self.version, last)
        rates = bars([], request=dict(REQUEST, stream='funding'))
        final = self.put(middle['version'], last, rates)
        ref = update(self.root/'ref', 'usdm', None, [bars(ROWS), rates])
        self.assertEqual(final['coverage'], ref['coverage'])
        self.assertEqual(read(self.root, 'usdm', final['version'], [A], MONTHS)['facts'],
                         read(self.root/'ref', 'usdm', ref['version'], [A], MONTHS)['facts'])
        self.assertEqual(len(read(self.root, 'usdm', self.version, [A], MONTHS)['facts']), 14)
        self.put(final['version'], self.overlap, rates)
        done = self.put(final['version'], self.short, rates)
        self.assertEqual([p['next_request'] for p in done['pages']], [None, None])

    def test_pointer_interruptions(self):
        original = updates._put
        for after in [False, True]:
            def interrupt(path, raw):
                if after:
                    original(path, raw)
                raise OSError('lost acknowledgement')
            with patch.object(updates, '_put', interrupt), self.assertRaises(OSError):
                self.put(self.version, self.overlap)
            stored = json.loads(self.pointer.read_bytes())['receipt']
            if not after:
                self.assertEqual(stored, self.first)
        self.assertEqual(stored['pages'][0]['next_request'], dict(REQUEST, start=S+2*H))
        request = self.root/'request.json'
        request.write_text(json.dumps(dict(root=str(self.root), parent=self.version, source='usdm',
                                           batches=[self.overlap])))
        args = dict(request=str(request), output=str(self.root/'cli'))
        result = subprocess.check_output([sys.executable, '-IB', '-m', 'fl2.operations',
                                          'market.update', json.dumps(args)])
        self.assertEqual(json.loads(result)['result'], stored)
        self.assertEqual(json.loads((self.root/'cli/result.json').read_bytes()), stored)

    def test_missing_inherited(self):
        full = self.put(self.version, bars(ROWS))
        version = full['version']
        manifest = json.loads((self.root/'editions'/f'{version}.json').read_bytes())
        digest = manifest['parts'][A+'/bars_1h/2026-10']['sha256']
        obj = self.root/'objects'/f'{digest}.parquet'
        moved = obj.rename(self.root/'away')
        previous = self.pointer.read_bytes()
        correction = bars([dict(ROWS[1], revision=1, close=111)], request=dict(REQUEST, end=S+2*H))
        with self.assertRaises(FileNotFoundError):
            self.put(version, correction)
        self.assertEqual(previous, self.pointer.read_bytes())
        self.assertEqual(self.put(self.version, bars(ROWS)), full)
        moved.rename(obj)
        result = self.put(version, correction)
        self.assertEqual((result['reads'], result['writes']), (1, 1))
        self.assertEqual(len(read(self.root, 'usdm', result['version'], [A], MONTHS)['facts']), 34)

    def test_input_conflicts(self):
        rate = dict(funding_time=S+17, funding_rate='0.001', mark_price=100, rate_type='actual')
        with self.assertRaisesRegex(ValueError, 'ambiguous settlement'):
            self.put(self.version, bars([rate, dict(rate, rate_type='other')], request=dict(REQUEST, stream='funding')))
        for override in [dict(asset='X'), dict(stream='funding'), dict(start=S), dict(end=S+2*H)]:
            with self.assertRaises(ValueError):
                self.put(self.version, dict(self.overlap, next_request=dict(self.overlap['next_request'], **override)))
        for evidence in [{}, dict(asset=A, source='venue', start=S, end=S+H, revision=1, available_at=None)]:
            with self.assertRaises(ValueError):
                self.put(self.version, dict(self.short, calendar=evidence))
