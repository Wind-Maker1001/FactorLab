import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import sys
sys.path.insert(0, str(Path(__file__).parents[2] / 'tools'))
try:
    import host_soak
    import perf_execution
    from soak_summary import summarize
finally:
    sys.path.pop(0)


class ResourceCoverage(TestCase):
    def test_repeated_sample_cannot_replace_missing_slot(self):
        root = Path(self.enterContext(TemporaryDirectory())) / 'run'
        now = 0.

        async def until(deadline):
            nonlocal now
            now = deadline + 60 if deadline == 60 else deadline

        asyncio.run(host_soak.run(root, 15, recover_every=4, resource_every=3,
                                  clock=lambda: now, until=until))
        original = summarize(root)
        self.assertEqual((original['executed'], original['missed']), (14, 1))
        segment, = original['resource_segments']
        self.assertEqual(segment['status'], 'complete')
        path = root / 'resources-0.jsonl'
        lines = path.read_bytes().splitlines(keepends=True)
        positions = {(row['phase'], row['index']): i
                     for i, row in enumerate(map(json.loads, lines))}
        self.assertLess(positions['before_recovery', 12], positions['sample', 12])
        self.assertIn(('before_recovery', 14), positions)
        first, second = positions['sample', 3], positions['sample', 6]
        recovery = positions['before_recovery', 4]
        for case, duplicate, remove in (('replacement', first, second),
                                        ('extra sample', first, None),
                                        ('extra recovery', recovery, None)):
            with self.subTest(case=case):
                changed = lines.copy()
                if remove is not None:
                    del changed[remove]
                changed.insert(duplicate, lines[duplicate])
                path.write_bytes(b''.join(changed))
                result = summarize(root)
                self.assertEqual(result['status'], 'complete')
                part, = result['resource_segments']
                self.assertEqual(part['status'], 'fragment')
                self.assertTrue(part['coverage_mismatch'])
                self.assertNotIn('after_close', part)
                if remove is not None:
                    self.assertEqual(part['records'], segment['records'])
