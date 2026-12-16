import asyncio
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fl2.host import Host
from fl2.alpaca import Alpaca
from fl2.exchange import Exchange

sys.path.insert(0, str(Path(__file__).parents[2] / 'tools'))
try:
    from host_soak import EPOCH, run
    from offline_dispatch import dispatch
finally:
    sys.path.pop(0)


class DispatchControl(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.now = 0

    async def until(self, deadline):
        self.now = deadline

    def test_control_before_feed(self):
        calls = []
        def strategy(asset, now, forecast, state, config):
            calls.append(('strategy', asset, now))
            return {}, state
        def quotes(asset, now):
            calls.append(('feed', asset, now))
            return {'X': dict(price=100000, volume=5, tradable=True)}
        installed = {'A': (1, strategy)}
        with Host(self.root, 'stock', installed) as stock:
            stock.portfolio.stop(1)
        with Host(self.root, 'stock', installed) as stock, Host(self.root, 'perp', installed) as perp:
            stock.portfolio.venue.online = False
            def observe(event, before):
                t = event['time']
                self.assertEqual(event['markets'], dict(stock='stopped' if t == 60 else 'halted', perp='decided'))
                if t == 60:
                    stock.portfolio.halt(61)
            asyncio.run(dispatch(dict(stock=stock, perp=perp), start=60, slots=2, interval=60,
                                 due=dict(stock=[60,120], perp=[60,120]), quotes=quotes,
                                 clock=lambda:self.now, until=self.until, observe=observe))
            self.assertEqual(stock.portfolio.account.decision_time, -1)
        self.assertEqual(calls, [(kind, 'perp', t) for t in (60,120) for kind in ('feed','strategy')])

    def simulate(self, restart=False, cadence=1):
        asyncio.run(run(self.root/'run', 3, interval=1, stock_every=1, recover_every=cadence,
                        restart=restart, clock=lambda:self.now, until=self.until))
        return [json.loads(line) for line in (self.root/'run'/'samples.jsonl').read_text().splitlines()]

    def test_stopped_restart(self):
        self.controlled_restart('stop', 'stopped')

    def test_halted_restart(self):
        self.controlled_restart('halt', 'halted')

    def controlled_restart(self, method, status):
        tick = Host.tick
        def interrupt(host, now, ticks):
            result = tick(host, now, ticks)
            if host.portfolio.account.asset == 'stock':
                getattr(host.portfolio, method)(now)
                raise InterruptedError
            return result
        with patch.object(Host, 'tick', interrupt), self.assertRaises(InterruptedError):
            self.simulate()
        send = Exchange.send
        def checked(venue, *args):
            if isinstance(venue.protocol, Alpaca):
                self.fail('controlled send')
            return send(venue, *args)
        with patch.object(Exchange, 'send', checked):
            rows = self.simulate(True)
        samples = [r['markets']['stock'] for r in rows if r['kind']=='sample']
        self.assertEqual([(s['status'], s['decision_time']) for s in samples],
                         [('already_committed', EPOCH), (status, EPOCH), (status, EPOCH)])
        self.assertEqual([r['consistent']['stock'] for r in rows if r['kind']=='recovery'], [True]*3)

    def test_halted_recovery_sample(self):
        tick = Host.tick
        def interrupt(host, now, ticks):
            p = host.portfolio
            if p.account.asset == 'stock' and now == EPOCH + 60:
                p.venue.trade(now, ticks)
                p.halt(now)
                raise InterruptedError
            return tick(host, now, ticks)
        with patch.object(Host, 'tick', interrupt), self.assertRaises(InterruptedError):
            self.simulate(cadence=3)
        rows = self.simulate(True, cadence=3)
        samples = [r['markets']['stock'] for r in rows if r['kind'] == 'sample']
        self.assertEqual([r['count'] for r in rows if r['kind'] == 'recovery'], [3])
        self.assertEqual([s['nav'] for s in samples], ['10000', '10000', '9999.85'])
        for sample in samples[1:]:
            self.assertEqual(sample['status'], 'halted')
            self.assertEqual(sample['decision_time'], EPOCH)
            self.assertEqual(sample['steps'], {'A': 1, 'B': 1})

    def test_lost_ack_is_not_replay(self):
        send = Exchange.send
        def lost(venue, *args):
            result = send(venue, *args)
            if isinstance(venue.protocol, Alpaca) and venue.time == EPOCH:
                raise ConnectionError
            return result
        with patch.object(Exchange, 'send', lost):
            rows = self.simulate(cadence=3)
        first = next(r for r in rows if r['kind']=='sample')['markets']['stock']
        self.assertEqual((first['status'], first['decision_time']), ('unknown', EPOCH))
