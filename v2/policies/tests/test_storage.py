import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import sys
from fl2.portfolio import Portfolio
sys.path.insert(0, str(Path(__file__).parents[2] / 'tools'))
try:
    import host_soak
    import perf_execution
    from soak_summary import summarize
finally:
    sys.path.pop(0)


def run(root, *, restart=False, interrupt=False):
    now = 0.
    async def until(t):
        nonlocal now
        if interrupt and t >= 300:
            raise InterruptedError
        now = t
    return asyncio.run(host_soak.run(root, 12, recover_every=4, resource_every=3,
                                     restart=restart, clock=lambda: now, until=until))


def files(root):
    sizes = {f.name: f.stat().st_size for f in root.iterdir()}
    main, wal, shm = [sum(v for k,v in sizes.items() if k.endswith(ext))
                      for ext in ('.sqlite', '-wal', '-shm')]
    samples = sizes['samples.jsonl']
    resources = sum(v for k,v in sizes.items() if k.startswith('resources-'))
    return dict(sqlite_main_bytes=main, sqlite_wal_bytes=wal, sqlite_shm_bytes=shm,
                sqlite_bytes=main+wal+shm, samples_log_bytes=samples, resources_log_bytes=resources,
                observed_storage_bytes=main+wal+shm+samples+resources)


class Storage(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory(dir=Path(__file__).parent))) / 'host'

    def test_live_and_closed(self):
        observations, closing = [], []
        original, close = host_soak._storage, Portfolio.close
        def observe(root):
            observed = files(root)
            observations.append(observed)
            self.assertEqual(original(root), observed)
            return observed
        def before(p):
            closing.append(files(self.root))
            close(p)
        with patch.object(host_soak, '_storage', observe), patch.object(Portfolio, 'close', before):
            result = run(self.root)
        self.assertNotIn('resource_segments', result)
        segment, = summarize(self.root)['resource_segments']
        self.assertEqual(segment['records'], 6)
        self.assertEqual(segment['before_recovery_records'], 3)
        rows = [json.loads(line) for line in (self.root/'resources-0.jsonl').read_bytes().splitlines()]
        for raw, actual in zip(rows, observations[:-1], strict=True):
            self.assertEqual({k:raw[k] for k in actual}, actual)
        peaks = segment['observed_peak_bytes']
        self.assertEqual(peaks, {k:max(row[k] for row in observations[:-1]) for k in peaks})
        self.assertEqual(peaks['sqlite_wal_bytes'], max(r['sqlite_wal_bytes'] for r in closing))
        self.assertEqual(segment['after_close'], files(self.root))

    def test_legacy(self):
        run(self.root)
        path = self.root/'resources-0.jsonl'
        rows = [json.loads(line) for line in path.read_bytes().splitlines()]
        with path.open('w', encoding='utf8') as stream:
            for r in rows:
                if r['phase'] != 'before_recovery':
                    for key in ('resources_log_bytes', 'observed_storage_bytes', 'after_close'):
                        r.pop(key, None)
                    print(json.dumps(r), file=stream)
        part, = summarize(self.root)['resource_segments']
        self.assertEqual((part['status'],part['records']), ('complete',6))
        self.assertNotIn('observed_peak_bytes',part)
        self.assertNotIn('after_close',part)

    def test_restart(self):
        with self.assertRaises(InterruptedError):
            run(self.root, interrupt=True)
        part, = summarize(self.root)['resource_segments']
        self.assertEqual(part['status'], 'fragment')
        self.assertNotIn('after_close',part)
        previous = (self.root/'resources-0.jsonl').stat().st_size
        run(self.root, restart=True)
        first, second = summarize(self.root)['resource_segments']
        self.assertEqual(first, part)
        self.assertEqual(second['resources_log_bytes']['first'], previous)
        self.assertEqual(second['after_close'], files(self.root))
        self.assertEqual(first['records']+second['records'], 7)
