"""Prediction-only SQLite journal with atomic page checkpoints and raw links."""
from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3

from factorlab.data.evidence import json_bytes, sha256, utc_now


class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.root / 'prediction.sqlite')
        self.db.executescript('''
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS records(
          key TEXT PRIMARY KEY, platform TEXT NOT NULL, kind TEXT NOT NULL,
          contract_id TEXT, event_at TEXT, received_at TEXT NOT NULL,
          raw_sha256 TEXT NOT NULL, payload TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS by_contract ON records(platform,contract_id,kind,event_at);
        CREATE TABLE IF NOT EXISTS checkpoints(name TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS gaps(
          id INTEGER PRIMARY KEY, platform TEXT, contract_id TEXT, start_at TEXT,
          end_at TEXT, reason TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS runs(
          id INTEGER PRIMARY KEY, started_at TEXT, ended_at TEXT, configuration TEXT,
          inserted INTEGER DEFAULT 0, duplicates INTEGER DEFAULT 0);
        ''')
        self.inserted = self.duplicates = 0

    def close(self):
        self.db.close()

    def checkpoint(self, name):
        row = self.db.execute('SELECT value FROM checkpoints WHERE name=?', (name,)).fetchone()
        return json.loads(row[0]) if row else None

    @staticmethod
    def key(value):
        source = value['source']
        identity = dict(value)
        # Metadata is versioned by semantic payload, not by collection time.
        if value['kind'] in {'Event', 'Contract', 'ResolutionRule', 'FeeSchedule', 'Settlement'}:
            identity['source'] = {'platform': source['platform']}
        elif value['kind'] == 'Trade':
            identity = {'platform': source['platform'], 'kind': 'Trade',
                        'contract_id': value['contract_id'], 'trade_id': value['trade_id']}
        elif value['kind'] == 'PriceObservation':
            identity['source'] = {'platform': source['platform'], 'event_at': source['event_at']}
        return sha256(json_bytes(identity))

    def page(self, records, *, checkpoint=None, value=None):
        inserted = duplicates = 0
        with self.db:
            for record in records:
                data = record.to_dict() if hasattr(record, 'to_dict') else record
                source = data['source']
                cursor = self.db.execute('INSERT OR IGNORE INTO records VALUES(?,?,?,?,?,?,?,?)',
                    (self.key(data), source['platform'], data['kind'], data.get('contract_id'),
                     source['event_at'], source['received_at'], source['raw_sha256'],
                     json_bytes(data).decode()))
                inserted += cursor.rowcount
                duplicates += 1 - cursor.rowcount
            if checkpoint is not None:
                self.db.execute('INSERT OR REPLACE INTO checkpoints VALUES(?,?)',
                                (checkpoint, json_bytes(value).decode()))
        self.inserted += inserted
        self.duplicates += duplicates
        return inserted, duplicates

    def gap(self, platform, contract_id, start_at, end_at, reason):
        with self.db:
            self.db.execute('INSERT INTO gaps(platform,contract_id,start_at,end_at,reason) VALUES(?,?,?,?,?)',
                            (platform, contract_id, start_at, end_at, reason))

    def records(self, *, platform=None, kind=None):
        clauses, args = [], []
        for column, value in [('platform', platform), ('kind', kind)]:
            if value is not None:
                clauses.append(column + '=?')
                args.append(value)
        query = 'SELECT payload FROM records' + (' WHERE ' + ' AND '.join(clauses) if clauses else '') + ' ORDER BY rowid'
        for row in self.db.execute(query, args):
            yield json.loads(row[0])

    @contextmanager
    def run(self, configuration):
        with self.db:
            cursor = self.db.execute('INSERT INTO runs(started_at,configuration) VALUES(?,?)',
                                    (utc_now(), json_bytes(configuration).decode()))
        before = self.inserted, self.duplicates
        try:
            yield cursor.lastrowid
        finally:
            with self.db:
                self.db.execute('UPDATE runs SET ended_at=?,inserted=?,duplicates=? WHERE id=?',
                    (utc_now(), self.inserted-before[0], self.duplicates-before[1], cursor.lastrowid))

    def export(self, destination):
        with Path(destination).open('wb') as stream:
            for record in self.records():
                stream.write(json_bytes(record))
