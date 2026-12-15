import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from importlib.util import module_from_spec, spec_from_file_location

spec = spec_from_file_location('offline_soak', Path(__file__).parents[2]/'tools'/'offline_soak.py')
soak = module_from_spec(spec)
spec.loader.exec_module(soak)
_schedule, execution, run = soak._schedule, soak.execution, soak.run


class Offline(unittest.TestCase):
    def test_missed_deadlines(self):
        now = 100.
        seen = []
        async def until(deadline):
            nonlocal now
            now = max(now, deadline)
        def sample(index, missed, late):
            nonlocal now
            seen.append((index, missed, late))
            now += {0: 25., 2: 1., 3: 40.}[index]
        tail = asyncio.run(_schedule(6, 10., lambda: now, until, sample))
        self.assertEqual(seen, [(0,0,0.), (2,1,5.), (3,0,0.)])
        self.assertEqual(tail, 2)

    def test_accounts(self):
        async def on_time(slots, interval, clock, until, sample):
            now = 0.

            async def advance(deadline):
                nonlocal now
                now = deadline

            return await _schedule(slots, interval, lambda: now, advance, sample)

        with TemporaryDirectory() as tmp, patch.object(soak, '_schedule', on_time):
            root = Path(tmp)/'trial'
            summary = asyncio.run(run(root, 5, .1, 3))
            self.assertEqual((summary['executed'], summary['missed']), (5, 0))
            self.assertTrue(all(summary['fills'].values()))
            samples = [json.loads(line) for line in (root/'samples.jsonl').read_text().splitlines()]
            checks = [r for r in samples if r['kind']=='recovery']
            self.assertEqual(len(checks), summary['recoveries'])
            self.assertTrue(all(all(c['consistent'].values()) for c in checks))
            self.assertEqual(len(list(root.glob('*.sqlite'))), 4)
            with self.assertRaises(FileExistsError):
                asyncio.run(run(root, 1))

    def test_recovery_difference(self):
        recover = execution.recover
        def altered(*args, **kwargs):
            result = recover(*args, **kwargs)
            result['stock']['nav'] = '0'
            return result
        with TemporaryDirectory() as tmp, patch.object(execution, 'recover', altered):
            with self.assertRaisesRegex(ValueError, 'state differs'):
                asyncio.run(run(Path(tmp)/'trial', 1))
