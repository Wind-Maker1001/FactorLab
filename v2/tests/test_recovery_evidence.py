from contextlib import closing
from decimal import Decimal as D
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase

from fl2.execution import Journal
from fl2.host import _apply
from fl2.ledger import Pool
from recovery_evidence import evidence


class Replay(Journal):
    def apply(self, event):
        _apply(self.account, event)


class RecoveryEvidence(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.market = self.root / 'stock-market.sqlite'
        with closing(sqlite3.connect(self.market)) as db:
            db.executescript('''CREATE TABLE simulation(asset, id);
                INSERT INTO simulation VALUES('stock','local');
                CREATE TABLE reports(seq INTEGER PRIMARY KEY, body TEXT);
                INSERT INTO reports VALUES(1,'{"kind":"accept","oid":"x","remote":5}');''')
        with self.journal() as j:
            order, _ = j.account.independent('A', 'X', 2, D('10'), D('100'), 'GTC', None, 900, [])
            j.append_many([dict(kind='opening', asset='stock', cash='100', simulation_id='local'),
                           dict(kind='binding', states={'A': dict(version='one', paused=True)}),
                           dict(kind='decision', time=60, orders={'x': order}),
                           dict(kind='sending', oid='x', attempt='one')])

    def journal(self):
        return Replay(self.root / 'stock-pool.sqlite', Pool('stock', '100'))

    def read(self, *ids):
        def files():
            return {p.name: p.read_bytes() for p in self.root.iterdir()}
        before = files()
        result = evidence(self.root, 'stock', ids)
        self.assertEqual(before, files())
        self.assertFalse(result['trading_authorized'])
        self.assertEqual(result['independent_reconciliation'], 'insufficient')
        return result

    def test_coverage_and_responsibility(self):
        first = self.read()
        self.assertEqual(first['reports']['status'], 'behind')
        self.assertEqual(first['unknown'], ['x'])
        with self.journal() as j:
            j.append_many([dict(kind='accept', oid='x', remote=5, seq=1),
                           dict(kind='cancel_attempt', oid='x', cancel_id='c')])
            j.checkpoint()
        cut = self.read()
        self.assertEqual(cut['reports']['status'], 'caught_up')
        self.assertEqual(cut['cancel_pending'], ['x'])
        self.assertEqual(cut['paused'], ['A'])
        self.assertEqual(self.read('absent')['status'], 'insufficient')
        with closing(sqlite3.connect(self.market)) as db, db:
            db.execute('UPDATE reports SET body=json_set(body,\'$.remote\',7)')
        conflict = self.read()
        self.assertEqual(conflict['reports']['status'], 'insufficient')
        self.assertEqual(conflict['cancel_pending'], ['x'])

    def test_late_execution(self):
        import json
        events = [dict(kind='accept', oid='x', remote=5),
                  dict(kind='terminal', oid='x', reason='canceled', cumulative=1),
                  dict(kind='fill', oid='x', symbol='X', qty=1, price='10', fee='0', fid='f')]
        for seq, event in enumerate(events, 1):
            if seq > 1:
                with closing(sqlite3.connect(self.market)) as db, db:
                    db.execute('INSERT INTO reports VALUES(?,?)', (seq, json.dumps(event)))
            with self.journal() as j:
                j.append(dict(event, seq=seq))
                j.checkpoint()
            cut = self.read('x')
            self.assertEqual(cut['reports'], dict(status='caught_up', cursor=seq, tail=seq))
            self.assertEqual(cut['awaiting_fills'], {'x': 1} if seq == 2 else {})
            self.assertEqual(D(cut['reserved']), 0 if seq == 3 else D('20.02'))
        self.assertEqual(cut['orders']['x']['released'], {'A': 1})
        self.assertEqual(cut['orders']['x']['closed_by'], 'fill')

    def test_pair(self):
        with closing(sqlite3.connect(self.market)) as db, db:
            db.execute("UPDATE simulation SET id='other'")
        self.assertEqual(self.read()['reports']['status'], 'insufficient')
        self.market.unlink()
        self.assertEqual(self.read()['reports']['status'], 'insufficient')
