import asyncio
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fl2.host import Host
import sys

sys.path.insert(0, str(Path(__file__).parents[2] / 'tools'))
try:
    from offline_dispatch import dispatch
finally:
    sys.path.pop(0)


def ticks(asset, now):
    price = (100 if now <= 120 else 99) if asset == 'stock' else (1000 if now <= 180 else 990)
    return {'X': dict(price=price, tradable=True, volume=20)}


def run(hosts, start, stop, stock, quotes=ticks, jumps=None):
    clock = 1000

    async def advance(deadline):
        nonlocal clock
        clock = (jumps or {}).get(deadline, deadline)

    return asyncio.run(dispatch(hosts, start=start, slots=(stop-start)//60, interval=60,
                                due={'stock': stock, 'perp': range(start, stop, 60)},
                                quotes=quotes, clock=lambda: clock, until=advance))


class DualMarket(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(TemporaryDirectory()))
        self.calls = {'stock': [], 'perp': []}

    def decide(self, asset, now, forecast, state, config):
        self.calls[asset].append(now)
        state.setdefault('slots', []).append(now)
        if asset == 'stock':
            qty, expiry = (2 if now == 120 else 9), 180
        elif now == 60:
            return {}, state
        else:
            qty, expiry = 10, (120 if now == 120 else 300)
        return {'one': dict(symbol='X', quantity=qty, expires_at=expiry)}, state

    def hosts(self, stock_decide=None):
        stack = self.stack.enter_context(ExitStack())
        return stack, {a: stack.enter_context(Host(self.root, a, {'one': (1, f)}))
                       for a, f in [('stock', stock_decide or self.decide), ('perp', self.decide)]}

    def test_pause_keeps_market_clock_running(self):
        _, hosts = self.hosts()
        stock = hosts['stock']
        stock.pause('one', 60)
        run(hosts, 60, 120, [60])
        self.assertEqual(stock.portfolio.venue.time, 60)
        stock.resume('one', 120)
        run(hosts, 120, 180, [120])
        self.assertEqual(self.calls, {'stock': [120], 'perp': [60, 120]})

    def test_absolute_jump_and_closed_market(self):
        _, hosts = self.hosts()
        requested = []

        def feed(a, t):
            requested.append((a, t))
            return ticks(a, t)

        result = run(hosts, 60, 420, [120, 180, 300], feed, {1060: 1185, 1300: 1430})
        self.assertEqual([(e['time'], e['skipped'], e['lag']) for e in result['events']],
                         [(60, 0, 0), (240, 2, 5), (300, 0, 0)])
        self.assertEqual(result['skipped_tail'], 1)
        self.assertEqual(requested, [('perp', 60), ('perp', 240), ('stock', 300), ('perp', 300)])
        self.assertEqual(self.calls['stock'], [300])

    def test_unknown_offline_restart_and_reopen(self):
        stack, hosts = self.hosts()
        stock = hosts['stock'].portfolio
        send = stock.venue.send

        def lost(*args):
            send(*args)
            raise ConnectionError('synthetic reply loss')

        with patch.object(stock.venue, 'send', lost):
            report = run(hosts, 60, 180, [120])
        self.assertEqual(report['events'][-1]['markets'], {'stock': 'unknown', 'perp': 'decided'})
        self.assertEqual(stock.account.pending['X-120']['status'], 'UNKNOWN')
        self.assertFalse(hosts['perp'].portfolio.account.pending)
        stack.close()
        stack, hosts = self.hosts()
        stock, perp = (hosts[a].portfolio for a in ('stock', 'perp'))
        stock.venue.online = False
        report = run(hosts, 120, 420, [120, 180, 240])
        self.assertEqual([e['markets'].get('stock') for e in report['events']],
                         ['already_committed', 'disconnected', 'disconnected', None, None])
        self.assertEqual(stock.venue.time, 240)
        self.assertEqual(stock.account.pending['X-120']['status'], 'UNKNOWN')
        self.assertEqual(perp.account.position('X'), 10)
        self.assertEqual(perp.account.decision_time, 360)
        stock.venue.online = True
        run(hosts, 420, 480, [420])
        self.assertEqual(stock.account.position('X'), 2)
        self.assertFalse(stock.account.pending)
        stack.close()
        _, hosts = self.hosts()
        report = run(hosts, 420, 600, [420, 480])
        self.assertEqual(report['events'][0]['markets'], dict(stock='already_committed', perp='already_committed'))
        self.assertEqual(self.calls, dict(stock=[120, 420, 480], perp=list(range(60, 541, 60))))
        for asset, host in hosts.items():
            p = host.portfolio
            self.assertEqual(p.account.state['one']['state']['slots'], self.calls[asset])
            self.assertEqual(p.account.count, 1)
            self.assertEqual(p.account.reserved, 0)
            self.assertEqual(p.account.position('X'), p.venue.position('X'))

    def test_feed_disconnect(self):
        _, hosts = self.hosts()

        def feed(asset, now):
            if asset == 'stock':
                raise ConnectionError('feed down')
            return ticks(asset, now)

        result = run(hosts, 60, 300, [120, 180], feed)
        self.assertEqual(result['events'][1]['markets']['stock'], 'feed_disconnected')
        self.assertEqual(self.calls, dict(stock=[], perp=[60, 120, 180, 240]))
        self.assertEqual(hosts['perp'].portfolio.account.position('X'), 10)

    def test_strategy_errors_propagate(self):
        for error in (ConnectionError, RuntimeError):
            def fail(*args):
                raise error('strategy failed')
            stack, hosts = self.hosts(fail)
            with self.assertRaisesRegex(error, 'strategy failed'):
                run(hosts, 120, 180, [120])
            stack.close()

    def test_invalid_due_or_missing_quotes(self):
        _, hosts = self.hosts()
        for due in ([90], [120, 120], [180]):
            with self.assertRaises(ValueError):
                run(hosts, 60, 180, due)
        with self.assertRaisesRegex(ValueError, 'missing due quotes'):
            run(hosts, 120, 180, [120], lambda *_: {})
