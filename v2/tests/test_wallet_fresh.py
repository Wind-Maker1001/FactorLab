import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from test_external_execution import session
from wallet_cut import compare


class FreshWallet(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.host, self.ticks, self.wire = session(self.root, 'perp')

    def read(self, **changes):
        def files():
            return {p.name: p.read_bytes() for p in self.root.iterdir() if p.is_file()}

        before = files()
        image = dict(self.wire.account_snapshot('s'), **changes)
        proof = self.wire.query_funding(
            dict(self.wire.scope, challenge='p', account_cut=image['account_cut'], through=image['through'])
        )
        result = compare(self.root, dict(image=image, proof=proof), challenge='s', funding_challenge='p')
        self.assertEqual(files(), before)
        self.assertFalse(result['trading_authorized'])
        return result

    def lose_history(self):
        with closing(sqlite3.connect(self.root / 'perp-market.sqlite')) as db:
            db.execute('DROP TABLE outstanding_fills')

    def test_first_receive(self):
        with self.host:
            self.host.pause('B', 1)
            self.host.portfolio.stop(2)
        before = self.read()
        self.assertEqual(before['wallet']['status'], 'matched', before)
        self.assertEqual(before['control'], 'STOPPED')
        self.assertTrue(before['instances']['B']['paused'])
        self.assertEqual(self.read(account='other')['wallet']['status'], 'insufficient')
        self.assertEqual(self.read(cash='9999.00')['wallet']['status'], 'difference')
        with session(self.root, 'perp')[0] as reopened:
            self.assertTrue(reopened.portfolio.reconcile(3))
        after = self.read()
        for key in ('seq', 'simulation_id', 'cursor', 'through', 'control', 'instances', 'wallet', 'funding'):
            self.assertEqual(before[key], after[key])
        self.lose_history()
        lost = self.read()
        self.assertEqual(lost['wallet']['status'], 'insufficient')
        self.assertEqual(lost['reason'], 'missing outstanding fill history')
        self.assertEqual(lost['control'], 'STOPPED')

    def test_live_missing_history(self):
        with self.host:
            self.assertTrue(self.host.tick(60, self.ticks))
        before = self.read()
        self.assertEqual(before['wallet']['status'], 'matched', before)
        self.lose_history()
        lost = self.read()
        self.assertEqual(lost['wallet']['status'], 'insufficient')
        self.assertEqual(lost['local']['reserved'], '66.78')
        self.assertEqual(lost['reason'], 'missing outstanding fill history')
