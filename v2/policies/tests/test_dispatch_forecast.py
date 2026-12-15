import asyncio
import sys
from pathlib import Path
from contextlib import ExitStack
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fl2.host import Host
from fl2.publication import windows

sys.path.insert(0, str(Path(__file__).parents[2] / 'tools'))
try:
    from offline_dispatch import dispatch
finally:
    sys.path.pop(0)


def decide(asset, now, forecast, state, config):
    owner = config['instance']
    if owner == 'A':
        state.setdefault('values', []).append(forecast['variance'])
    elif forecast is not None:
        raise AssertionError('rule received forecast')
    state.setdefault('slots', []).append(now)
    return {}, state


def quotes(asset, now):
    return {'X': dict(price=100 if asset == 'stock' else 100000, volume=5, tradable=True)}


class ForecastDispatch(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = stack.enter_context(TemporaryDirectory())
        inputs = {'A': dict(model='m', model_version=1, unit='u')}
        self.hosts = {a: stack.enter_context(Host(root, a, {k:(1, decide) for k in 'AB'}, inputs=inputs))
                      for a in ('stock', 'perp')}
        self.now = 0

    async def until(self, deadline):
        self.now = 120 if deadline == 60 else deadline

    def drive(self, slots, feed=quotes, **kwargs):
        return asyncio.run(dispatch(self.hosts, start=60, slots=slots, interval=60,
                                    due={a:range(60, 60*(slots+1), 60) for a in self.hosts},
                                    clock=lambda:self.now, until=self.until, quotes=feed, **kwargs))['events']

    def test_actual_slots(self):
        calls, events = [], {}
        rows = [dict(asset=a, model='m', version=1, unit='u', observed_at=30, published_at=t,
                     effective_at=t, expires_at=t+60, variance=t) for a in self.hosts
                for t in (120, 180, 240, 300, 420)]
        views = {tick['time']:w for tick,w in windows(rows, ({'time':t} for t in range(60,481,60)))}
        def forecasts(asset, now):
            calls.append((asset, now))
            return views[now]
        def feed(asset, now):
            if asset == 'stock' and now == 240:
                raise ConnectionError
            return quotes(asset, now)
        stock = self.hosts['stock'].portfolio
        def observe(event, before):
            t = event['time']
            events[t] = event
            if t == 60:
                stock.stop(61)
            if t == 180:
                stock.clear_stop(181)
        selected = {t:{'A','B'} for t in views}
        selected.update({420:set(), 480:{'B'}})
        self.drive(8, feed, forecasts=forecasts, observe=observe, instance_due={'stock':selected})
        self.assertEqual(calls, [(a,t) for t in (60,180,240,300,360,420,480) for a in self.hosts
                                 if not (a == 'stock' and t in (180,240))])
        self.assertEqual(events[180]['skipped'], 1)
        self.assertEqual(events[180]['markets']['stock'], 'stopped')
        self.assertEqual(events[240]['markets']['stock'], 'feed_disconnected')
        for t in (180,240,300,420):
            self.assertNotIn('unavailable', events[t])
        for t in (60,360):
            for a in self.hosts:
                self.assertEqual(events[t]['markets'][a], 'decided')
                self.assertEqual(set(events[t]['unavailable'][a]), {'A'})
                self.assertIn(str(t), events[t]['unavailable'][a]['A'])
        self.assertEqual(set(events[480]['unavailable']), {'perp'})
        self.hosts['perp'].unavailable.clear()
        self.assertIn('missing', events[480]['unavailable']['perp']['A'])
        self.assertEqual(stock.account.state['A']['state']['values'], [300])
        self.assertEqual(stock.account.state['B']['state']['slots'], [60,300,360,480])
        perp = self.hosts['perp'].portfolio.account
        self.assertEqual(perp.state['A']['state']['values'], [180,240,300,420])
        self.assertEqual(perp.state['B']['state']['slots'], list(events))

    def test_source_error_with_unknown(self):
        def fail(asset, now):
            raise ConnectionError('forecast source')
        stock = self.hosts['stock']
        with patch.dict(stock.portfolio.account.pending, {'X-1':{'status':'UNKNOWN'}}), \
                patch.object(stock, 'tick') as tick, self.assertRaisesRegex(ConnectionError, 'forecast source'):
            self.drive(1, forecasts=fail)
        tick.assert_not_called()

    def test_legacy_shape(self):
        event, = self.drive(1)
        self.assertEqual(set(event), {'time','lag','skipped','markets'})
        self.assertEqual(event['markets'], {'stock':'decided','perp':'decided'})
