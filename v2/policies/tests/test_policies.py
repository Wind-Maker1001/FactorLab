import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from fl2.execution import Book, execute
from fl2.ledger import Account, plan
from fl2.simulation import simulate
from fl2policies import compare, replay, decide, freeze, rules, volatility_target
from fl2.venues import Venue


def forecast(asset='stock', model='garch11'):
    return dict(asset=asset, model=model, observed_at=0, published_at=1, expires_at=601,
                unit='pct^2', horizon='1-session', variance=1 if model == 'garch11' else 4)


def tick(time, asset='stock', volume=2):
    return dict(asset=asset, time=time, volume=volume, price=100, tradable=time != 120,
                funding=0.001 if time == 240 and asset == 'perp' else 0)


class Finance(unittest.TestCase):
    def test_published_variance_on_either_side_of_lot_boundary(self):
        for asset, variance, qty in [('stock', 39.682539682539684, 9), ('stock', 39.68253968253968, 10),
                                     ('perp', 76.10350076103501, 5), ('perp', 76.103500761035, 6)]:
            account = Account(asset)
            account.mark(100, 1)
            data = dict(forecast(asset), variance=variance)
            targets, _ = decide(asset, 1, data, {}, rules('garch11', False))
            self.assertEqual(plan(account, targets)['qty'], qty)

    def test_result_semantics(self):
        config = dict(rules('unrelated'), instance='client')
        for field, value, message in [('unit', 'decimal', 'unit'), ('horizon', '1-minute', 'horizon'),
                                      ('expires_at', 60, 'validity'), ('published_at', 80, 'validity')]:
            with self.assertRaisesRegex(ValueError, message):
                volatility_target('stock', 60, forecast() | {field:value}, {}, config)
        target, _ = volatility_target('stock', 60, forecast(model='unknown'), {}, config)
        self.assertEqual(target['client']['expires_at'], 120)

    def test_stale_and_schedule(self):
        p = rules('garch11')
        f = forecast()
        for t, value in [(0, f), (601, f), (60, None)]:
            self.assertEqual(decide('stock', t, value, {}, p), ({}, {}))
        targets, state = decide('stock', 1, f, {}, p)
        self.assertAlmostEqual(float(targets['risk']['weight']), 10 / 252**0.5)
        self.assertIn('fixed', targets)
        self.assertNotIn('fixed', decide('stock', 61, f, state, p)[0])
        self.assertIn('fixed', decide('stock', 300, f, state, p)[0])


class Recovery(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = self.root / 'stock.sqlite'
        self.venue = Venue(self.root / 'stock-venue.sqlite', 'stock')
        self.addCleanup(self.venue.db.close)
        self.intent = dict(kind='decision', state={}, targets={}, order=dict(
            oid='a', qty=5, limit='101', expires_at=120))

    def test_interrupted_mark(self):
        package = rules('garch11')
        events = [(tick(i), forecast()) for i in (60, 120, 180, 240)]
        with Book(self.db, 'stock') as b:
            list(execute(b, self.venue, events[:2], package, decide))
            with patch.object(b, 'append_many', side_effect=InterruptedError):
                with self.assertRaises(InterruptedError):
                    list(execute(b, self.venue, events[2:], package, decide))
        with Book(self.db, 'stock') as b:
            list(execute(b, self.venue, events, package, decide))
            self.assertEqual(list(b.trace()), list(simulate(events, 'stock', package, decide)))

    def test_pair(self):
        assets = ['stock', 'perp']
        fixtures = {'forecasts': [forecast(a, m) for a in assets for m in ['garch11', 'ewma']],
                    'minutes': [tick(i, a) for a in assets for i in range(60, 721, 60)]}
        for name, rows in fixtures.items():
            (self.root / f'{name}.json').write_text(json.dumps(rows))
        for row in fixtures['forecasts']:
            row.update(sample='test', version=1)
        publication = dict(sample='test', split='fixture', assets={
            a: dict(model='garch11', model_version=1, selection_end=0,
                    forecasts=[r for r in fixtures['forecasts'] if r['asset']==a and r['model']=='garch11'])
            for a in assets})
        (self.root / 'predictions.json').write_text(json.dumps(publication))
        freeze(self.root)
        baseline = compare(self.root)
        actual = replay(self.root)
        self.assertEqual(replay(self.root, resume=actual.run), actual)
        def restart(asset):
            with Book(actual.run / f'{asset}.sqlite', asset) as b:
                return b.account.snapshot()
        with ThreadPoolExecutor(2) as pool:
            snapshots = list(pool.map(restart, assets))
        for asset, snapshot in zip(assets, snapshots):
            self.assertEqual(baseline[asset + '-pair'], actual[asset])
            self.assertEqual(actual[asset]['decisions'], 9)
            for key, value in snapshot.items():
                self.assertEqual(actual[asset]['final'][key], value)
