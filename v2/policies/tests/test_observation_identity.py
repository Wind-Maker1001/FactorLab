import asyncio
import json
import shutil
from unittest.mock import patch
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from fl2.host import Host, status

sys.path.insert(0, str(Path(__file__).parents[2] / 'tools'))
try:
    from host_soak import run, strategy
    from soak_summary import summarize
finally:
    sys.path.pop(0)


def simulate(root, *, restart=False, interrupt=False):
    clock = 0

    async def until(deadline):
        nonlocal clock
        clock = deadline
        if interrupt and deadline == (0 if restart else 2):
            raise InterruptedError

    return asyncio.run(run(root, 6, interval=1, recover_every=3, clock=lambda: clock,
                           until=until, restart=restart))


def old_log(root):
    path = root / 'samples.jsonl'
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    for row in rows:
        row.pop('accounts', None)
        row.pop('simulation_ids', None)
        row.pop('prefixes', None)
        for market in row.get('markets', {}).values():
            market.pop('account', None)
            market.pop('simulation_id', None)
    path.write_text(''.join(json.dumps(row) + '\n' for row in rows))


class ObservationIdentity(TestCase):
    def test_other_stopped_pair_rejected_before_append(self):
        with TemporaryDirectory() as tmp:
            a, b = (Path(tmp) / name for name in ('a', 'b'))
            for root in (a, b):
                with self.assertRaises(InterruptedError):
                    simulate(root, interrupt=True)
            for asset in ('stock', 'perp'):
                original, other = status(a, asset), status(b, asset)
                self.assertEqual(original['decision_time'], other['decision_time'])
                self.assertNotEqual(original['simulation_id'], other['simulation_id'])
                with Host(b, asset, {k: (1, strategy) for k in 'AB'}) as host:
                    host.portfolio.stop(other['decision_time'])
                mixed = Path(tmp) / asset
                shutil.copytree(a, mixed)
                for file in b.glob(f'{asset}-*.sqlite*'):
                    shutil.copyfile(file, mixed / file.name)
                log = mixed / 'samples.jsonl'
                before = log.read_bytes()
                with self.assertRaisesRegex(ValueError, asset + ' simulation identity mismatch'):
                    simulate(mixed, restart=True)
                self.assertEqual(log.read_bytes(), before)
                self.assertEqual(status(mixed, asset)['control'], 'STOPPED')
                history = summarize(mixed)['history_identity'][asset]
                self.assertEqual(history['simulation_id'], original['simulation_id'])
            result = simulate(b, restart=True)
            self.assertTrue(result['recovery_consistent'])
            for asset in ('stock', 'perp'):
                self.assertEqual(result['history_identity'][asset]['status'], 'consistent')
                self.assertGreater(result['markets'][asset]['stopped'], 0)

    def test_old_and_mixed_history(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / 'mixed'
            with self.assertRaises(InterruptedError):
                simulate(root, interrupt=True)
            old_log(root)
            result = simulate(root, restart=True)
            self.assertTrue(result['recovery_consistent'])
            self.assertEqual(summarize(root), result)
            for asset in ('stock', 'perp'):
                self.assertEqual(result['history_identity'][asset],
                                 dict(status='unverified', simulation_id=status(root, asset)['simulation_id']))
            old_log(root)
            self.assertEqual(result.pop('history_prefix'), dict(stock='unverified', perp='unverified'))
            result.pop('history_identity')
            for market in result['markets'].values():
                market.pop('last_obligations')
            for row in result['segments']:
                row.pop('simulation_ids', None)
                row.pop('prefixes', None)
            (root / 'summary.json').write_text(json.dumps(result))
            report = summarize(root)
            self.assertEqual(report['history_identity']['perp'], dict(status='unverified'))
            for market in report['markets'].values():
                self.assertNotIn('last_obligations', market)
            self.assertTrue(report['recovery_consistent'])

    def test_same_identity_divergence_before_writer(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / 'original'
            with self.assertRaises(InterruptedError):
                simulate(root, interrupt=True)
            installed = {k:(1, strategy) for k in 'AB'}
            for asset in ('stock', 'perp'):
                for mode in ('rollback', 'fork', 'longer'):
                    target = Path(tmp) / (asset + mode)
                    shutil.copytree(root, target)
                    stamp = status(root, asset)['decision_time'] + 1
                    with Host(target, asset, installed) as host:
                        host.portfolio.stop(stamp)
                        host.pause('B', stamp)
                    with self.assertRaises(InterruptedError):
                        simulate(target, restart=True, interrupt=True)
                    for file in root.glob(f'{asset}-*.sqlite*'):
                        shutil.copyfile(file, target / file.name)
                    if mode != 'rollback':
                        with Host(target, asset, installed) as host:
                            host.portfolio.halt(stamp)
                            host.pause('B', stamp)
                            if mode == 'longer':
                                host.pause('A', stamp)
                    path = target / 'samples.jsonl'
                    before = path.read_bytes()
                    observed = json.loads(before.splitlines()[-1])['prefixes'][asset]['seq']
                    actual = status(target, asset)['seq']
                    self.assertEqual((actual > observed) - (actual < observed),
                                     {'rollback': -1, 'fork': 0, 'longer': 1}[mode])
                    with patch('host_soak.Host', side_effect=AssertionError('writer opened')):
                        with self.assertRaisesRegex(ValueError, asset + ' observed journal prefix mismatch'):
                            simulate(target, restart=True)
                    self.assertEqual(path.read_bytes(), before)

    def test_legal_control_suffix(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / 'suffix'
            with self.assertRaises(InterruptedError):
                simulate(root, interrupt=True)
            stamp = status(root, 'perp')['decision_time'] + 1
            with Host(root, 'perp', {k:(1, strategy) for k in 'AB'}) as host:
                host.pause('B', stamp)
                host.portfolio.stop(stamp)
            result = simulate(root, restart=True)
            self.assertEqual(result['history_prefix'], dict(stock='recorded', perp='recorded'))
            self.assertEqual(status(root, 'perp')['control'], 'STOPPED')
            self.assertTrue(status(root, 'perp')['instances']['B']['paused'])
