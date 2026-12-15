from copy import deepcopy
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fl2.host import Host


def ticks(price=100):
    return {'X': dict(price=price, volume=10, tradable=True)}


class Due(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = directory.name
        self.calls = {'fast': [], 'slow': []}
        self.installed = {name: (1, self.decide) for name in self.calls}

    def decide(self, asset, now, forecast, state, config):
        owner = config['instance']
        self.calls[owner].append(now)
        state.setdefault('slots', []).append(now)
        return {owner: dict(symbol='X', quantity=len(state['slots']), expires_at=now+60)}, state

    def test_periods_gap_and_no_split(self):
        with Host(self.root, 'stock', self.installed) as host:
            self.assertTrue(host.tick(60, ticks(), due={'fast'}))
            self.assertFalse(host.tick(60, ticks(), due={'slow'}))
            self.assertTrue(host.tick(120, ticks(), due={'fast'}))
            self.assertTrue(host.tick(240, ticks(), due={'fast'}))
            self.assertFalse(host.tick(180, ticks(), due={'slow'}))
            self.assertEqual(host.portfolio.account.state['slow']['state'], {})
            self.assertTrue(host.tick(360, ticks(), due=frozenset(self.installed)))
            self.assertEqual(host.portfolio.account.pending['X-360']['owners'], {'fast': 1, 'slow': 1})
            slow = deepcopy(host.portfolio.account.state['slow'])
            self.assertTrue(host.tick(420, ticks(), due={'fast'}))
            self.assertEqual(host.portfolio.account.positions['X'], {'fast': 4, 'slow': 1})
            self.assertEqual(host.portfolio.account.pending['X-420']['owners'], {'fast': 1})
            self.assertEqual(host.portfolio.account.state['slow'], slow)
            self.assertEqual(self.calls, {'fast': [60, 120, 240, 360, 420], 'slow': [360]})

    def test_pause_checkpoint_and_restart(self):
        with Host(self.root, 'stock', self.installed) as host:
            host.tick(60, ticks())
            host.pause('slow', 61)
            host.portfolio.checkpoint()
        with Host(self.root, 'stock', self.installed) as host:
            self.assertTrue(host.tick(120, ticks(), due={'slow', 'fast'}))
            self.assertEqual(host.portfolio.account.positions['X'], {'fast': 1, 'slow': 1})
            self.assertEqual(host.portfolio.account.state['slow']['state']['slots'], [60])
            host.resume('slow', 120)
            self.assertFalse(host.tick(120, ticks(), due={'slow'}))
            self.assertTrue(host.tick(180, ticks(), due=set()))
        with Host(self.root, 'stock', self.installed) as host:
            self.assertFalse(host.tick(180, ticks(), due={'slow'}))
            self.assertTrue(host.tick(240, ticks(), due={'slow'}))
            self.assertEqual(host.portfolio.account.pending['X-240']['owners'], {'slow': 1})
            self.assertEqual(self.calls, {'fast': [60, 120], 'slow': [60, 240]})

    def test_empty_reconciles_lost_ack_and_consumes_slot(self):
        with Host(self.root, 'stock', self.installed) as host:
            venue = host.portfolio.venue
            send = venue.send

            def lost(*args):
                send(*args)
                raise ConnectionError('lost reply')

            with patch.object(venue, 'send', lost), self.assertRaises(ConnectionError):
                host.tick(60, ticks(), due={'slow'})
            self.assertEqual(host.portfolio.account.pending['X-60']['status'], 'UNKNOWN')
        with Host(self.root, 'stock', self.installed) as host:
            a = host.portfolio.account
            before = deepcopy(a.state)
            self.assertTrue(host.tick(120, ticks(99), due=set()))
            self.assertEqual(a.state, before)
            self.assertEqual((host.portfolio.venue.time, a.time, a.decision_time), (120, 120, 120))
            self.assertEqual(a.positions['X'], {'slow': 1})
            self.assertEqual(a.marks['X'], 99)
            self.assertEqual(a.reserved, 0)
            self.assertFalse(a.pending)
            self.assertFalse(host.tick(120, ticks(), due={'fast'}))
            self.assertEqual(self.calls, {'fast': [], 'slow': [60]})

    def test_bad_selection_does_not_advance_market(self):
        with Host(self.root, 'stock', self.installed) as host:
            for due in ({'unknown'}, 'fast'):
                with self.assertRaises(ValueError):
                    host.tick(60, ticks(), due=due)
            self.assertLess(host.portfolio.venue.time, 60)
            self.assertTrue(host.tick(60, ticks()))
            self.assertEqual(self.calls, {'fast': [60], 'slow': [60]})
