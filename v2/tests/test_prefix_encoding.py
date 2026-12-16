import json
import sqlite3
from unittest import TestCase
from unittest.mock import patch

from fl2.portfolio import Portfolio, ReportConflict


class PrefixEncoding(TestCase):
    def setUp(self):
        self.pool = object.__new__(Portfolio)
        self.pool.db = sqlite3.connect(':memory:')
        self.exchange = sqlite3.connect(':memory:')
        self.addCleanup(self.pool.db.close)
        self.addCleanup(self.exchange.close)
        self.pool.db.execute('CREATE TABLE events(seq INTEGER PRIMARY KEY, body)')
        self.exchange.execute('CREATE TABLE reports(seq INTEGER PRIMARY KEY, body)')

    def pair(self, original, receipt):
        self.exchange.execute('INSERT OR REPLACE INTO reports VALUES(1,?)', (original,))
        self.pool.db.execute('INSERT OR REPLACE INTO events VALUES(1,?)', (receipt,))
        self.pool._check_prefix(self.exchange, 1)

    def test_extension_and_legacy_encodings(self):
        fact = dict(kind='accept', remote=1, symbol='中', extra={'k': [1, '"}']})
        raw = json.dumps(fact)
        receipt = json.dumps(dict(fact, seq=1, received_at=7))
        with patch.object(self.pool, '_checked_report', wraps=self.pool._checked_report) as semantic:
            self.pair(raw, receipt)
            semantic.assert_not_called()
            self.pair(json.dumps(fact, sort_keys=True, ensure_ascii=False, separators=(',', ':')), receipt)
            self.pair(raw.encode(), receipt)
            self.pair(json.dumps(dict(fact, received_at=99)), json.dumps(dict(fact, seq=1)))
            self.pair(json.dumps(dict(fact, received_at=99, seq=42)), receipt)
            self.assertEqual(semantic.call_count, 4)

    def test_duplicate_keys_and_reserved_fields(self):
        raw = '{"kind":"accept","remote":false,"remote":1,"seq":99,"received_at":false}'
        self.pair(raw, raw[:-1] + ', "seq": 1, "received_at": 7}')
        self.pair(raw, '{"kind":"accept","remote":1,"seq":1}')
        for change in ('"remote":true,"seq":1', '"remote":1,"seq":true',
                       '"remote":1,"remote":2,"seq":1'):
            with self.subTest(change=change), self.assertRaises(ReportConflict):
                self.pair(raw, '{"kind":"accept",' + change + '}')

    def test_nested_and_nonfinite_values(self):
        raw = '{"kind":"mark","data":[{"price":NaN}]}'
        with patch.object(self.pool, '_checked_report', wraps=self.pool._checked_report) as semantic:
            self.pair(raw, raw[:-1] + ', "seq": 1, "received_at": 7}')
            semantic.assert_called_once()
        with self.assertRaises(ReportConflict):
            self.pair(raw, '{"kind":"mark","data":[{"price":0}],"seq":1}')
