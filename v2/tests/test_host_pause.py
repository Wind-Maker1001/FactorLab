from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from fl2.host import Host


class Pause(TestCase):
    def test_shared_order(self):
        for asset in ('stock', 'perp'):
            for checkpoint in (False, True):
                with self.subTest(asset=asset, checkpoint=checkpoint), TemporaryDirectory() as root:
                    self.exercise(root, asset, checkpoint)

    def exercise(self, root, asset, checkpoint):
        calls = {'A': [], 'B': []}

        def decide(asset, now, forecast, state, config):
            owner = config['instance']
            calls[owner].append(now)
            state.setdefault('slots', []).append(now)
            quantity = 2 if now == 60 else 3
            return {owner: dict(symbol='X', quantity=quantity, expires_at=now+60)}, state

        def ticks(volume):
            return {'X': dict(price=100 if asset == 'stock' else 100000, volume=volume, tradable=True)}

        installed = {k: (1, decide) for k in calls}
        with Host(root, asset, installed) as h:
            h.tick(60, ticks(4))
            p = h.portfolio
            before = p.account.reserved
            h.pause('A', 120)
            self.assertEqual(p.account.reserved, before)
            self.assertEqual(p.account.pending['X-60']['owners'], {'A': 2, 'B': 2})
            if checkpoint:
                p.checkpoint()

        with Host(root, asset, installed) as h:
            a = h.portfolio.account
            self.assertFalse(h.tick(90, ticks(4)))
            self.assertTrue(h.tick(120, ticks(4)))
            self.assertEqual(a.positions['X'], {'A': 2, 'B': 2})
            self.assertEqual(a.pending['X-120']['owners'], {'B': 1})
            with self.assertRaisesRegex(ValueError, 'paused'):
                h.switch('A', 2, decide, 120, state={})
            self.assertTrue(h.tick(180, ticks(4)))
            self.assertEqual(a.positions['X'], {'A': 2, 'B': 3})
            self.assertFalse(a.pending)
            self.assertEqual(a.reserved, 0)
            self.assertEqual(a.state['A']['state']['slots'], [60])
            self.assertEqual(calls, {'A': [60], 'B': [60,120,180]})
            h.resume('A', 240)
            if checkpoint:
                h.portfolio.checkpoint()

        with Host(root, asset, installed) as h:
            self.assertFalse(h.tick(210, ticks(4)))
            self.assertTrue(h.tick(240, ticks(4)))
            self.assertEqual(h.portfolio.account.state['A']['state']['slots'], [60,240])
            self.assertEqual(h.portfolio.account.pending['X-240']['owners'], {'A': 1})
            self.assertFalse(h.tick(240, ticks(4)))
            self.assertEqual(calls['A'], [60,240])

    def test_all_paused_and_retroactive_control(self):
        def forbidden(*args):
            self.fail('unexpected callback')
        with TemporaryDirectory() as root, Host(root, 'stock', {'A': (1, forbidden)}) as h:
            h.pause('A', 60)
            with self.assertRaises(ValueError):
                h.resume('A', 59)
            with self.assertRaises(ValueError):
                h.pause('other', 60)
            self.assertTrue(h.tick(60, {'X': dict(price=100, volume=1, tradable=True)}))
            h.resume('A', 60)
            self.assertFalse(h.tick(60, {}))
            self.assertEqual(h.portfolio.account.count, 0)
