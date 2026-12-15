import asyncio
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'tools'))
import host_soak as soak
import simulation_backup as backup


class SlotBackup(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.source = self.root/'source'
        self.clock = 0.

    def observe(self, path, **options):
        async def until(deadline):
            self.clock = max(deadline, self.clock)
        with patch.object(soak.time, 'time', return_value=1000.):
            asyncio.run(soak.run(path, 7, recover_every=3, resource_every=2,
                                 clock=lambda: self.clock, until=until, **options))
        return soak.summarize(path)

    def samples(self, path):
        return [r for r in map(json.loads, (path/'samples.jsonl').read_text().splitlines())
                if r['kind']=='sample']

    def test_overlap_and_restore(self):
        copy = backup.backup_open_observation
        def measured(*args):
            result = copy(*args)
            self.clock += .25
            return result
        with patch.object(backup, 'backup_open_observation', measured):
            result = self.observe(self.source, backup_every=3)
        samples = self.samples(self.source)
        self.assertEqual([r['index'] for r in samples if 'backup' in r], [2,5])
        self.assertEqual(result['backups']['saved'], 2)
        self.assertEqual(result['backups']['seconds'], .5)
        self.assertEqual(result['scheduled_to_completion_p99_seconds'], .25)
        self.assertTrue(result['recovery_consistent'])
        snapshots = self.source/'backups'
        size = sum(f.stat().st_size for f in snapshots.glob('*/*'))
        self.assertEqual(result['backups']['bytes'], size)
        segment = result['resource_segments'][0]
        self.assertEqual(segment['after_close']['backup_bytes'], size)
        self.assertEqual(segment['observed_peak_bytes']['backup_bytes'], size)
        self.assertEqual(segment['after_close']['observed_storage_bytes'],
                         sum(f.stat().st_size for f in self.source.iterdir()
                             if f.name.endswith(('.jsonl','.sqlite'))) + size)
        for index in (2,5):
            target = self.root/str(index)
            restored = self.observe(target, backup=snapshots/str(index))
            self.assertEqual(restored['excluded_before_slot'], index+1)
            self.assertNotIn('backups', restored)
            self.assertEqual([r['markets'] for r in self.samples(target)],
                             [r['markets'] for r in samples[index+1:]])

    def test_copy_failure_preserves_borrowed_connections(self):
        connect = sqlite3.connect
        original = backup.backup_open_observation
        def broken(source, target, portfolios):
            def fail_third(path, *args, **kwargs):
                if Path(path).name == 'perp-pool.sqlite':
                    raise sqlite3.OperationalError('copy interrupted')
                return connect(path,*args,**kwargs)
            with patch.object(sqlite3, 'connect', fail_third):
                with self.assertRaisesRegex(sqlite3.OperationalError,'copy interrupted') as error:
                    original(source,target,portfolios)
            for p in portfolios.values():
                self.assertEqual(p.db.execute('select max(seq) from events').fetchone()[0],p.db.execute('select count(*) from events').fetchone()[0])
                self.assertEqual(p.account.remote_cursor,p.venue.report_tail)
            raise error.exception
        with patch.object(backup,'backup_open_observation',broken):
            result = self.observe(self.source,backup_every=2)
        self.assertEqual(result['backups']['failed'],3)
        self.assertFalse(list((self.source/'backups').iterdir()))
        self.assertEqual(result['executed'],7)
        self.assertTrue(result['recovery_consistent'])
        backup.backup_observation(self.source,self.root/'offline')
