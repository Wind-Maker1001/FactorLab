import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from runpy import run_path

summarize = run_path(str(Path(__file__).parents[2] / 'tools' / 'soak_summary.py'))['summarize']


class ResourceSummary(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.env = dict(workload=2, slots=8, stride=dict(stock=2, perp=1), resource_every=2)
        (self.root/'samples.jsonl').write_text('{"kind":"start","offset":0}\n'*2)

    def report(self):
        (self.root/'environment.json').write_text(json.dumps(self.env))
        return summarize(self.root)

    def emit(self, i, phase, elapsed, cpu, rss, wal, pid=12, index=None):
        row = dict(index=index, segment=i, phase=phase, pid=pid, elapsed_seconds=elapsed,
                   process_cpu_seconds=cpu, rss_bytes=rss, process_peak_rss_bytes=500,
                   sqlite_main_bytes=20, sqlite_wal_bytes=wal, sqlite_shm_bytes=4,
                   sqlite_bytes=24+wal, samples_log_bytes=100+elapsed)
        with (self.root/f'resources-{i}.jsonl').open('a') as out:
            print(json.dumps(row), file=out)

    def test_segments(self):
        self.emit(0,'start',10,2,100,90)
        self.emit(0,'sample',12,5,300,40,index=1)
        self.emit(0,'sample',14,8,120,0,index=3)
        self.emit(1,'start',0,0,20,30)
        self.emit(1,'end',8,1,40,45)
        a,b = self.report()['resource_segments']
        self.assertEqual((a['status'],a['observed_seconds'],a['process_cpu_seconds'],a['average_cpu_percent_one_core']),('fragment',4,6,150))
        self.assertEqual((a['sampled_peak_rss_bytes'],a['process_peak_rss_bytes']),(300,500))
        self.assertEqual(a['rss_bytes'],dict(first=100,last=120,change=20))
        self.assertEqual(a['sqlite_bytes'],dict(first=114,last=24,change=-90))
        self.assertEqual(a['sqlite_wal_bytes']['change'],-90)
        self.assertEqual(a['samples_log_bytes']['change'],4)
        self.assertEqual((b['status'],b['average_cpu_percent_one_core']),('complete',12.5))

    def test_partial_and_missing(self):
        self.emit(0,'start',3,2,100,90)
        with (self.root/'resources-0.jsonl').open('ab') as out:
            out.write(b'{"phase":"end"')
        a,b = self.report()['resource_segments']
        self.assertTrue(a['truncated'] and b['missing'])
        self.assertEqual((a['status'],b['status']),('fragment','fragment'))
        self.assertIsNone(a['average_cpu_percent_one_core'])

    def test_mixed_process(self):
        self.emit(0,'start',0,0,100,90)
        self.emit(0,'end',2,1,100,90,pid=13)
        with self.assertRaises(ValueError):
            self.report()

    def test_legacy(self):
        del self.env['resource_every']
        self.assertNotIn('resource_segments', self.report())
