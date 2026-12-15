import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from runpy import run_path

summarize = run_path(str(Path(__file__).parents[2]/'tools'/'soak_summary.py'))['summarize']


class Evidence(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.env = dict(workload=1, slots=105, interval=95, recover_every=50,
                        synthetic_start=1000, synthetic_step=60, core='synthetic-core',
                        policies='synthetic-policy', sqlite='fixture', python='fixture')
        self.write('environment.json', self.env)
        self.log = self.root/'samples.jsonl'

    def write(self, name, data):
        (self.root/name).write_text(json.dumps(data), encoding='utf8')

    def generate(self, count, final=False, failed=False):
        with self.log.open('w', encoding='utf8') as f:
            for i in range(1,count+1):
                index = i + int(i>=20)
                stamp = 1000+60*index
                if i%50 == 0:
                    print(json.dumps(dict(kind='recovery', time=stamp,
                                          consistent=dict(stock=True, perp=not failed))), file=f)
                    if failed:
                        return
                print(json.dumps(dict(kind='sample', index=index, time=stamp, missed=int(i in (1,20)),
                                      lateness=i%7, seconds=i-i%7,
                                      markets=dict(stock=dict(fills=1),perp=dict(fills=2)))), file=f)
            if final and count%50:
                print(json.dumps(dict(kind='recovery', time=stamp,
                                      consistent=dict(stock=True, perp=True))), file=f)
        if final:
            self.write('summary.json', dict(executed=count,missed=105-count,overruns=count-95,
                       max_seconds=98,max_lateness=6,recoveries=(count+49)//50,elapsed=9900,
                       fills=dict(stock=count,perp=count*2)))

    def test_nearest_rank_and_final_recovery(self):
        for n in (99,100,101):
            self.generate(n,final=True)
            r = summarize(self.root)
            self.assertEqual(r['status'], 'complete')
            self.assertEqual(r['scheduled_to_completion_p99_seconds'], {99:99,100:99,101:100}[n])
            self.assertEqual((r['missed'], r['unobserved']), (105-n,0))
            self.assertEqual(r['overruns'],n-95)
            self.assertEqual(r['environment'],self.env)
            self.assertTrue(r['recovery_consistent'])

    def test_interrupted_tail(self):
        self.generate(40)
        with self.log.open('ab') as f:
            f.write(b'{"kind":"sam')
        r = summarize(self.root)
        self.assertEqual((r['status'],r['executed'],r['missed'],r['unobserved']), ('fragment',40,2,63))
        self.assertTrue(r['truncated'])
        self.assertIsNone(r['recovery_consistent'])

    def test_failed_recovery_before_sample(self):
        self.generate(50,failed=True)
        r = summarize(self.root)
        self.assertEqual(r['executed'],49)
        self.assertFalse(r['recovery_consistent'])
        self.assertEqual(r['recovery_failures'],dict(stock=0,perp=1))

    def test_empty_fragment(self):
        self.generate(0)
        r = summarize(self.root)
        self.assertEqual(r['unobserved'],105)
        self.assertIsNone(r['scheduled_to_completion_p99_seconds'])

    def test_inconsistent_completion(self):
        self.generate(100,final=True)
        self.generate(99)
        with self.assertRaises(ValueError):
            summarize(self.root)

    def test_partial_summary(self):
        self.generate(100)
        (self.root/'summary.json').write_text('{"executed":100,',encoding='utf8')
        self.assertEqual(summarize(self.root)['status'],'fragment')
