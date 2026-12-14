from datetime import datetime, timezone
from importlib.util import find_spec
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fl2.history import query
from fl2.partitions import read
from fl2.updates import HOUR, page, update


START = int(datetime(2026, 9, 30, 22, tzinfo=timezone.utc).timestamp()) * 1000
T = START + 6 * HOUR
ASSET = 'BTCUSDT'
MONTHS = ['2026-09', '2026-10']


def bars(indices, revision=0):
    rows = [dict(open_time=START+i*HOUR, close_time=START+(i+1)*HOUR-1,
                 open=100, high=120, low=90, close=100+i+10*revision, volume=1, quote_volume=100,
                 revision=revision, available_at=T if revision else T-1) for i in indices]
    return page(ASSET, 'bars_1h', rows[0]['open_time'], rows[-1]['close_time']+1, rows,
                complete=True, received_at=T+1)


def funding():
    rows = [dict(funding_time=START+delta, funding_rate=rate, mark_price=100, rate_type='actual')
            for delta, rate in [(1, '0.0001'), (3*HOUR+73, '-0.0002')]]
    return page(ASSET, 'funding', START, START+4*HOUR, rows, complete=True, received_at=T+1)


@unittest.skipUnless(find_spec('pyarrow'), 'requires pyarrow')
class UpdateTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def publish(self, parent, *batches):
        return update(self.root, 'usdm', parent, batches)

    def snapshot(self, version):
        return read(self.root, 'usdm', version, [ASSET], MONTHS)

    def test_backfill(self):
        first = self.publish(None, bars([0, 1, 3]), funding())
        self.assertEqual(first['gaps'][ASSET+'/bars_1h/2026-10'], [START+3*HOUR-1])
        full = update(self.root/'full', 'usdm', None, [bars(range(4)), funding()])
        filled = self.publish(first['version'], bars([1, 2, 3]))
        self.assertEqual(filled['coverage'], full['coverage'])
        self.assertEqual(filled['gaps'], full['gaps'])
        self.assertEqual(self.snapshot(filled['version'])['facts'],
                         read(self.root/'full', 'usdm', full['version'], [ASSET], MONTHS)['facts'])
        self.assertEqual(self.publish(filled['version'], funding(), bars(range(4)))['writes'], 0)

    def test_revision(self):
        old = self.publish(None, bars(range(4)), funding())['version']
        new = self.publish(old, bars([1], 1))
        self.assertEqual(new['changed'], [ASSET+'/bars_1h/2026-09'])
        for version, cutoff, price in [(old, None, 101), (new['version'], T-1, 101),
                                       (new['version'], T, 111), (new['version'], None, 111)]:
            result = query(self.snapshot(version), source='usdm', version=version, asset=ASSET,
                           fields=['close'], start=START, end=T, cutoff=cutoff)
            self.assertEqual([r['value'] for r in result['rows']], [100, price, 102, 103])
        with self.assertRaisesRegex(ValueError, 'stale'):
            self.publish(old, bars([0], 1))

    def test_interrupted(self):
        from fl2.updates import _put
        def stop(path, raw):
            if path.name == 'current.json':
                raise OSError('interrupted')
            _put(path, raw)
        with patch('fl2.updates._put', stop), self.assertRaises(OSError):
            self.publish(None, bars(range(4)))
        receipt = self.publish(None, bars(range(4)))
        self.assertEqual(receipt, self.publish(None, bars(range(4))))
        part = next((self.root/'objects').glob('*.parquet'))
        part.write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError, 'digest'):
            self.publish(receipt['version'], bars(range(4)))
