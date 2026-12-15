"""Offline integration: synthetic seconds, separate exchange journals, no wall clock."""
import asyncio
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fl2.host import Host
from runpy import run_path

_schedule = run_path(str(Path(__file__).parents[2] / 'tools' / 'offline_soak.py'))['_schedule']


STOCK_WINDOWS = ((120, 300), (420, 540))


def ticks(asset, now):
    price = 99 if asset == 'stock' and now >= 180 else 100
    if asset == 'perp':
        price = 990 if now >= 240 else 1000
    return {'X': dict(price=price, tradable=True, volume=20)}


class DualMarket(unittest.TestCase):
    def test_disconnect_restart_and_independent_expiry(self):
        calls = {'stock': [], 'perp': []}

        def decide(asset, now, forecast, state, config):
            calls[asset].append(now)
            state.setdefault('slots', []).append(now)
            # The two targets have independent validity, not exchange order TTLs.
            expiry = {'stock': 180, 'perp': 120}[asset]
            qty = 2 if asset == 'stock' else 10
            if asset == 'perp' and now == 60:
                return {}, state
            if asset == 'perp' and now >= 180:
                expiry = 300
            if asset == 'stock' and now >= 420:
                qty = 9
            return {'one': dict(symbol='X', quantity=qty, expires_at=expiry)}, state

        with TemporaryDirectory() as directory, ExitStack() as stack:
            def open_hosts():
                return {a: stack.enter_context(Host(Path(directory), a, {'one': (1, decide)})) for a in calls}

            hosts = open_hosts()
            clock = 60

            async def advance(deadline):
                nonlocal clock
                clock = deadline

            def sample(index, skipped, lag):
                nonlocal hosts
                now = 60 * (index + 1)
                self.assertEqual((clock, skipped, lag), (now, 0, 0))
                if now == 180:
                    stack.close()
                    hosts = open_hosts()
                    hosts['stock'].portfolio.venue.online = False
                    for asset, host in hosts.items():
                        self.assertFalse(host.tick(120, ticks(asset, 120)))
                stock, perp = hosts['stock'], hosts['perp']
                venue = stock.portfolio.venue
                if now == 120:
                    send = venue.send

                    def lost(*args):
                        send(*args)
                        raise ConnectionError('synthetic acknowledgement loss')

                    with patch.object(venue, 'send', lost), self.assertRaises(ConnectionError):
                        stock.tick(now, ticks('stock', now))
                    self.assertEqual(stock.portfolio.account.pending['X-120']['status'], 'UNKNOWN')
                elif any(start <= now < end for start, end in STOCK_WINDOWS):
                    venue.online = now >= 420
                    self.assertEqual(stock.tick(now, ticks('stock', now)), venue.online)
                self.assertTrue(perp.tick(now, ticks('perp', now)))
                if now == 120:
                    self.assertFalse(perp.portfolio.account.pending)
                if now == 180:
                    self.assertEqual(perp.portfolio.account.pending['X-180']['send_before'], 240)
                if 180 <= now < 420:
                    self.assertEqual(stock.portfolio.account.pending['X-120']['status'], 'UNKNOWN')
                    self.assertEqual(stock.portfolio.account.decision_time, 120)
                if now >= 240:
                    self.assertEqual(perp.portfolio.account.position('X'), 10)
                if now in (300, 360):
                    self.assertEqual(venue.time, 240)
                if now == 420:
                    self.assertEqual(stock.portfolio.account.position('X'), 2)
                    self.assertFalse(stock.portfolio.account.pending)
                    stack.close()
                    hosts = open_hosts()
                    for asset, host in hosts.items():
                        self.assertFalse(host.tick(now, ticks(asset, now)))

            self.assertEqual(asyncio.run(_schedule(9, 60, lambda: clock, advance, sample)), 0)
            self.assertEqual(calls, {'stock': [120, 420, 480], 'perp': list(range(60, 541, 60))})
            for asset, host in hosts.items():
                account = host.portfolio.account
                self.assertEqual(account.state['one']['state']['slots'], calls[asset])
                self.assertEqual(account.count, 1)
                self.assertEqual(account.reserved, 0)
                self.assertEqual(account.position('X'), 2 if asset == 'stock' else 10)
                self.assertEqual(host.portfolio.venue.position('X'), account.position('X'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
