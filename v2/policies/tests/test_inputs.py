import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from fl2.execution import replay, Book
from fl2.ledger import Account, plan
from fl2.simulation import instances, stream
from fl2policies import fixed_budget, volatility_target

ROW = dict(asset='stock', sample='s', model='m', version=1, variance=4, unit='pct^2',
           horizon='1-session', observed_at=1, known_at=2, published_at=3, expires_at=120)
TICK = dict(asset='stock', price=100, volume=10, tradable=True)
RISK = dict(version=1, model='m', model_version=1, risk=.10, cap=1, years={'stock': 252})
RULE = dict(version=1, period=300, fixed=.08)


class Inputs(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.minutes = self.root / 'minutes.json'
        self.minutes.write_text(json.dumps([dict(TICK, time=t) for t in (60, 120)]))

    def replay(self, rows, dual=False, installed=1):
        specs = dict(rule=RULE, one=RISK)
        callbacks = dict(rule=(1, fixed_budget))
        observations, errors = [], []
        def risk(a, t, f, s, c):
            self.assertNotIn('state', f)
            observations.append((t, c['instance'], dict(f)))
            return volatility_target(a, t, f, s, c)
        risk.parameters = volatility_target.parameters
        risk.validate_forecast = volatility_target.validate_forecast
        if installed:
            callbacks['one'] = installed, risk
        if dual:
            specs['two'] = dict(RISK, model='n')
            callbacks['two'] = 1, risk
        config = dict(assets=dict(stock=dict(instances=specs, forecasts=rows)))
        (self.root / 'rules.json').write_text(json.dumps(config))
        run = replay(self.root, instances(callbacks, lambda *e: errors.append(e))).run
        self.addCleanup(shutil.rmtree, run)
        with Book(run / 'stock.sqlite', 'stock') as book:
            return list(book.trace()), book.account.state, observations, errors

    def test_window_clock(self):
        from fl2.publication import windows
        from fl2.simulation import simulate

        calls = []
        def external(asset, now, forecast, state, config):
            calls.append(now)
            return {'one': dict(weight='.12', expires_at=now+60, version=1)}, state

        decide = instances(dict(rule=(1, fixed_budget), one=(1, external)), lambda *args: None)
        config = dict(instances=dict(rule=RULE, one=dict(version=1, model='m', model_version=1)))
        row = dict(ROW, published_at=120, expires_at=180)
        _, cached = next(windows([row], [dict(TICK, time=120)]))
        for source in (row, cached):
            for now in (60, 120, 180, 120, 60):
                result = next(simulate([(dict(TICK, time=now), source)], 'stock', config, decide))
                self.assertEqual(sum(result['order']['owners'].values()), 20 if now == 120 else 8)
        self.assertEqual(calls, [120]*4)

    def test_selection(self):
        other = dict(ROW, model='n', variance=9)
        account = Account('stock')
        account.mark(100, 60)
        targets = {}
        for name, fn, row, spec in [('rule', fixed_budget, None, RULE), ('one', volatility_target, ROW, RISK),
                                    ('two', volatility_target, other, dict(RISK, model='n'))]:
            targets.update(fn('stock', 60, row, {}, dict(spec, instance=name))[0])
        control = plan(account, targets)
        self.assertEqual(control['owners'], {'rule': 8, 'one': 31, 'two': 20})
        result = self.replay([ROW, other], True)
        self.assertEqual(result, self.replay([other, ROW], True))
        self.assertEqual(result[0][0]['order'], control)
        self.assertEqual(result[0][1]['position'], '10')
        self.assertEqual(self.replay([ROW]), self.replay([ROW, ROW]))
        self.assertEqual(self.replay([ROW])[0][0]['order']['qty'], 39)
        conflict = dict(ROW, variance=9)
        rejected = self.replay([ROW, conflict])
        self.assertEqual(rejected, self.replay([conflict, ROW]))
        self.assertIn('conflict', rejected[3][0][1])
        self.assertEqual(rejected[0][0]['order']['qty'], 8)

    def test_validity(self):
        future = dict(ROW, effective_at=120, expires_at=180, revision=1, variance=9, state={'fit': 1})
        trace, _, seen, _ = self.replay([ROW, future])
        self.assertEqual([r['variance'] for _, _, r in seen[:2]], [4, 9])
        self.assertEqual(trace[0], self.replay([ROW, dict(future, variance=16)])[0][0])
        self.assertEqual(self.replay([ROW])[0][1]['targets'], {})

    def test_malformed(self):
        for key, value in [('measure', ['Q']), ('measure', 'Q'), ('quantity', {}), ('quantity', 'return'),
                           ('published_at', None), ('observed_at', False), ('known_at', 4), ('effective_at', []),
                           ('expires_at', 1), ('revision', True), ('version', True), ('variance', float('nan')),
                           ('variance', -1), ('sample', {}), ('horizon', []), ('unit', 'USD')]:
            with self.subTest(key=key, value=value):
                trace, _, _, errors = self.replay([dict(ROW, **{key: value})])
                self.assertEqual(trace[0]['order']['qty'], 8)
                self.assertIn(key, errors[0][1])
        self.assertIn('published_at', self.replay([{k:v for k,v in ROW.items() if k != 'published_at'}])[3][0][1])
        for installed in (None, 2):
            self.assertEqual(self.replay([ROW], installed=installed)[0][0]['order']['qty'], 8)

    def test_single_stream(self):
        for key in ('market', 'symbol', 'kind'):
            self.minutes.write_text(json.dumps([dict(TICK, time=60, **{key: name}, revision=i)
                                                for i, name in enumerate(('A','B'))]))
            with self.assertRaisesRegex(ValueError, key):
                list(stream(self.root, 'stock', []))
