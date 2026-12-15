import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import sys

sys.path.insert(0, str(Path(__file__).parents[2] / 'tools'))
try:
    import host_soak as h
    import perf_execution
    from soak_summary import summarize
finally:
    sys.path.pop(0)


class Resources(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)/'run'

    def drive(self, every=2, restart=False, stop=False):
        now = [0.]
        async def until(deadline):
            if stop and deadline == 2:
                raise InterruptedError
            now[0] = deadline
        return asyncio.run(h.run(self.root,5,interval=1,recover_every=3,resource_every=every,
                                 restart=restart,clock=lambda:now[0],until=until))

    def rows(self, segment):
        return [json.loads(line) for line in (self.root/f'resources-{segment}.jsonl').read_text().splitlines()]

    def test_segment(self):
        with patch('perf_execution.memory',return_value=dict(rss=123,peak=456)), \
             patch('host_soak.time.process_time',side_effect=[10,10,11,50,50,51,52,53,54]):
            with self.assertRaises(InterruptedError):
                self.drive(stop=True)
            result = self.drive(restart=True)
        report = summarize(self.root)
        segments = report.pop('resource_segments')
        self.assertEqual([s['status'] for s in segments], ['fragment', 'complete'])
        self.assertEqual(result, report)
        self.assertEqual(result, json.loads((self.root/'summary.json').read_text(encoding='utf8')))
        first,second = self.rows(0),self.rows(1)
        self.assertEqual([(r['phase'],r['index'],r['process_cpu_seconds']) for r in first],
                         [('start',None,0),('sample',1,1)])
        self.assertEqual([(r['phase'],r['index'],r['process_cpu_seconds']) for r in second],
                         [('start',None,0),('before_recovery',2,1),('sample',3,2),
                          ('before_recovery',4,3),('end',4,4)])
        for row in second:
            self.assertEqual((row['segment'],row['rss_bytes'],row['process_peak_rss_bytes']),(1,123,456))
        self.assertEqual(second[-1]['samples_log_bytes'],(self.root/'samples.jsonl').stat().st_size)
        self.assertGreater(second[-1]['samples_log_bytes'],first[-1]['samples_log_bytes'])
        self.assertEqual(result['markets']['perp']['actual'],5)

    def test_storage(self):
        self.root.mkdir()
        for name in ('stock-pool','stock-market','perp-pool','perp-market'):
            (self.root/(name+'.sqlite')).write_bytes(b'abc')
        for name,n in [('stock-pool.sqlite-wal',7),('perp-market.sqlite-wal',11),
                       ('stock-market.sqlite-shm',5),('samples.jsonl',31),('unrelated.sqlite',100)]:
            (self.root/name).write_bytes(bytes(n))
        self.assertEqual(h._storage(self.root),dict(sqlite_main_bytes=12,sqlite_wal_bytes=18,
                         sqlite_shm_bytes=5,sqlite_bytes=35,samples_log_bytes=31,
                         resources_log_bytes=0,observed_storage_bytes=66))

    def test_linux_rss(self):
        import perf_execution as perf
        status = 'VmSize: 999 kB\nVmHWM: 84 kB\nVmRSS: 32 kB\n'
        with patch.object(perf, 'os') as platform, patch.object(perf, 'Path') as path:
            platform.name = 'posix'
            path.return_value.read_text.return_value = status
            self.assertEqual(perf.memory(), {'rss': 32768, 'peak': 86016})
            path.assert_called_once_with('/proc/self/status')

    def test_default(self):
        result = self.drive(every=0)
        self.assertNotIn('resource_every',result['environment'])
        self.assertFalse(list(self.root.glob('resources-*')))
        report = summarize(self.root)
        self.assertNotIn('resource_segments', report)
        self.assertEqual(result, report)
        self.assertEqual(result, json.loads((self.root/'summary.json').read_text(encoding='utf8')))
