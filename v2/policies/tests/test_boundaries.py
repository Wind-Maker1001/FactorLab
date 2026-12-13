import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from fl2.execution import prepare
from fl2.ledger import Account, plan
from fl2.simulation import decision, instances, stream
from fl2policies import fixed_budget, freeze_budget, budget_replay, volatility_target


def minute(time, price=100):
    return dict(asset='stock', time=time, volume=10, price=price, tradable=True)


RULE = dict(instance='one', version=1, period=300, fixed=.08)


class Boundaries(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.minutes = self.root / 'minutes.json'
        self.account = Account('stock')
        self.account.mark(100, 60)

    def test_sell_remaining_own_lots(self):
        a = self.account
        target = dict(one=dict(weight='-0.08', expires_at=360))
        self.assertIsNone(plan(a, target))
        a.order('buy', 12, 100, {'one': 5, 'two': 7})
        a.fill('buy', '1', 12, 100, 0)
        a.order('sell', -3, 100, {'one': 3})
        self.assertEqual(plan(a, target)['qty'], -2)
        a.fill('sell', '2', -1, 100, 0)
        self.assertEqual(plan(a, target)['owners'], {'one': 2})
        a.cancel('sell')
        self.assertEqual(plan(a, target)['qty'], -4)

    def test_schedule_and_implementation(self):
        self.minutes.write_text(json.dumps(list(map(minute, [60, 120, 300, 360]))))
        freeze_budget(self.root, {'stock': dict(RULE, initial={'next': 300})})
        result = budget_replay(self.root)
        trace = json.loads((result.run / 'stock-execution.json').read_text())
        self.assertEqual([r['time'] for r in trace if r['order']], [300])
        self.assertEqual(result['stock']['final']['position'], '8')
        def bind(fn):
            return instances({'one': (1, fn)}, self.fail)
        path, _ = prepare(self.root, bind(fixed_budget))
        with self.assertRaisesRegex(ValueError, 'identity'):
            prepare(self.root, bind(volatility_target), resume=path)

    def test_mixed(self):
        risk = dict(version=1, model='m', model_version=1, years={'stock': 252}, risk=.1, cap=1)
        config = dict(instances=dict(one=dict(RULE, parameters=dict(options=dict(threshold=17))), risk=risk))
        row = dict(asset='stock', model='m', version=1, observed_at=0, published_at=1,
                   expires_at=120, unit='pct^2', horizon='1-session', variance=1)
        errors = []
        def external(a, t, f, s, c):
            self.assertEqual(c['options']['threshold'], 17)
            for obj, key in [(c['account'], 'cash'), (c['account'], 'reserved'),
                             (c['account']['positions'], 'one'), (c['account']['pending']['o']['owners'], 'one')]:
                with self.assertRaises(TypeError):
                    obj[key] = 0
            return fixed_budget(a, t, f, s, c)
        self.account.order('o', 1, 100, {'one': 1})
        fn = instances(dict(one=(1, external), risk=(1, volatility_target)), lambda *e: errors.append(e))
        for key, value in dict(version=True, variance=-1, unit='USD', horizon='1m').items():
            targets, _, order = decision(self.account, minute(60), dict(row, **{key: value}), config, fn)
            self.assertEqual(set(targets), {'one'})
            self.assertEqual(order['qty'], 7)
            self.assertIn(key, errors[-1][1])

    def test_conflict(self):
        for prices in ((100, 200), (200, 100)):
            self.minutes.write_text(json.dumps([minute(60, p) for p in prices]))
            with self.assertRaisesRegex(ValueError, 'conflict'):
                list(stream(self.root, 'stock', []))
        self.minutes.write_text(json.dumps([minute(60), minute(60), dict(minute(60, 200), revision=2, known_at=120)]))
        self.assertEqual(list(stream(self.root, 'stock', [])), [(minute(60), None)])
