import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'tools'))
import host_soak
from soak_summary import summarize


def segment(root, index):
    now = 0.
    count = 0

    async def until(deadline):
        nonlocal now, count
        if index < 2 and count == (13, 14)[index]:
            raise InterruptedError
        now = deadline
        count += 1

    try:
        asyncio.run(host_soak.run(root, 60, restart=bool(index), resource_every=4,
                                  recover_every=10, clock=lambda: now, until=until))
    except InterruptedError:
        if index == 2:
            raise
    print(os.getpid())


class ResourceSegments(TestCase):
    def test_segment_restarts(self):
        root = Path(self.enterContext(TemporaryDirectory())) / 'run'
        history = []
        for i in range(3):
            pid = int(subprocess.check_output([sys.executable, '-B', __file__, root, str(i)],
                                              env=dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path))))
            rows = summarize(root)['resource_segments']
            self.assertEqual(rows[:-1], history)
            part = rows[-1]
            history.append(part)
            path = root / f'resources-{i}.jsonl'
            lines = path.read_bytes().splitlines(keepends=True)
            raw = list(map(json.loads, lines))
            self.assertEqual(part['pid'], pid)
            self.assertEqual(part['process_peak_rss_bytes'], max(x['process_peak_rss_bytes'] for x in raw))
            self.assertEqual(part['sampled_peak_rss_bytes'], max(x['rss_bytes'] for x in raw))
            self.assertEqual(part['observed_peak_bytes']['sqlite_bytes'], max(x['sqlite_bytes'] for x in raw))
            if i < 2:
                self.assertEqual(part['status'], 'fragment')
                self.assertNotIn('after_close', part)
            else:
                self.assertEqual(part['after_close'], host_soak._storage(root))
        for phase, key in [('sample', 'missing_samples'), ('before_recovery', 'missing_before_recovery')]:
            pos = next(j for j, row in enumerate(raw) if row['phase'] == phase)
            path.write_bytes(b''.join(lines[:pos] + lines[pos+1:]))
            part = summarize(root)['resource_segments'][-1]
            self.assertEqual(part[key], 1)
            self.assertEqual(part['status'], 'fragment')
            self.assertNotIn('after_close', part)
        for content in (b''.join(lines)[:-5], None):
            if content is None:
                path.unlink()
            else:
                path.write_bytes(content)
            part = summarize(root)['resource_segments'][-1]
            self.assertEqual(part['status'], 'fragment')
            self.assertNotIn('after_close', part)


if __name__ == '__main__':
    segment(Path(sys.argv[1]), int(sys.argv[2]))
