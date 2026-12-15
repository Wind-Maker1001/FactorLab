import asyncio
import sys
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from fl2.host import Host

sys.path.insert(0, str(Path(__file__).parents[2] / 'tools'))
try:
    from offline_dispatch import dispatch
finally:
    sys.path.pop(0)


class InstanceSchedule(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = stack.enter_context(TemporaryDirectory())
        self.calls = []
        self.hosts = {a: stack.enter_context(Host(root, a, {k: (1, self.decide) for k in ('fast', 'slow')}))
                      for a in ('stock', 'perp')}
        self.times = range(60, 361, 60)

    def decide(self, asset, now, forecast, state, config):
        owner = config['instance']
        self.calls.append((asset, now, owner))
        state.setdefault('seen', []).append(now)
        if asset == 'stock' and now == 60:
            return {owner: dict(symbol='X', quantity=2, expires_at=120)}, state
        return {}, state

    def play(self, selection, *, skip=False, disconnect=False):
        wall = 0

        async def advance(deadline):
            nonlocal wall
            wall = 3 if skip and deadline == 2 else deadline

        self.snapshots = {}

        def observe(event, before):
            events.append(event)
            self.snapshots[event['time']] = self.hosts['stock'].portfolio.account.position('X')

        def quotes(asset, t):
            if asset == 'stock' and disconnect:
                if t == 180:
                    raise ConnectionError('synthetic feed outage')
                self.hosts[asset].portfolio.venue.online = t != 240
            return {'X': dict(price=100 if t == 60 else 99, volume=10, tradable=True)}

        events = []
        asyncio.run(dispatch(self.hosts, start=60, slots=6, interval=60, wall_interval=1,
                                    due=dict.fromkeys(self.hosts, self.times), instance_due=selection,
                                    clock=lambda: wall, until=advance, quotes=quotes, observe=observe))
        return events

    def test_jump_and_trading_only(self):
        stock = {t: {'fast'} for t in self.times}
        stock.update({120: set(), 180: {'slow'}, 360: {'fast', 'slow'}})
        events = self.play({'stock': stock}, skip=True)
        self.assertEqual([(e['time'], e['skipped']) for e in events],
                         [(60, 0), (120, 0), (240, 1), (300, 0), (360, 0)])
        account = self.hosts['stock'].portfolio.account
        self.assertEqual(account.positions, {'X': {'fast': 2}})
        self.assertEqual(account.state['fast']['state']['seen'], [60, 240, 300, 360])
        self.assertEqual(account.state['slow']['state']['seen'], [360])
        self.assertEqual([t for a, t, _ in self.calls if a == 'perp'],
                         [60, 60, 120, 120, 240, 240, 300, 300, 360, 360])
        self.assertEqual((self.snapshots[60], self.snapshots[120]), (0, 2))

    def test_disconnection(self):
        events = self.play({'stock': {t: {'fast'} for t in self.times},
                            'perp': {t: {'slow'} for t in self.times}}, disconnect=True)
        self.assertEqual(events[2]['markets']['stock'], 'feed_disconnected')
        self.assertEqual(events[3]['markets']['stock'], 'disconnected')
        self.assertEqual([(t, k) for a, t, k in self.calls if a == 'perp'], [(t, 'slow') for t in self.times])
        self.assertEqual([(t, k) for a, t, k in self.calls if a == 'stock'],
                         [(t, 'fast') for t in (60, 120, 300, 360)])

    def test_incomplete_selection_does_not_activate_all(self):
        with self.assertRaises(ValueError):
            self.play({'stock': {60: set()}})
        self.assertFalse(self.calls)
