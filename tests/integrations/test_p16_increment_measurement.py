"""Incremental acquisition must honor persisted cursors and bounded retention."""
from datetime import datetime, timezone, timedelta
import importlib.util
from pathlib import Path
import sqlite3

import pytest


ROOT = Path(__file__).resolve().parents[2]
module_spec = importlib.util.spec_from_file_location('p16_increment', ROOT/'tools/measure_p16_increment.py')
# The measurement tools share the same local capture module.
import sys
sys.path.insert(0, str(ROOT/'tools'))
try:
    module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(module)
finally:
    sys.path.pop(0)


def database():
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE bars(symbol TEXT,closed_at TEXT,payload TEXT,PRIMARY KEY(symbol,closed_at))')
    for i in range(30):
        db.execute('INSERT INTO bars VALUES(?,?,?)', (f'S{i}USDT', datetime.fromtimestamp(3600, timezone.utc).isoformat(), '{}'))
    db.commit()
    return db


class Reader:
    def __init__(self):
        self.calls = []

    def request(self, method, path, params, *, signed):
        self.calls.append(params)
        return [[3600000, '10', '12', '9', '11', '3', 7199999, '31.25']]


def test_increment_requests_only_new_hour_and_restart_needs_no_klines():
    with database() as db:
        reader = Reader()
        result = module.advance(db, reader, 7200000)
        assert result['new_bars'] == 30
        assert all(p['startTime'] == 3600000 and p['endTime'] == 7199999 and p['limit'] == 1 for p in reader.calls)
        assert len(reader.calls) == 30
        assert module.advance(db, reader, 7200000)['new_bars'] == 0
        assert len(reader.calls) == 30


def test_oversized_gap_fails_before_http():
    with database() as db:
        reader = Reader()
        with pytest.raises(ValueError, match='outside declared bound'):
            module.advance(db, reader, 26*3600000)
        assert reader.calls == []


def test_full_window_rolls_without_growing_shared_cache():
    with database() as db:
        first = datetime.fromtimestamp(3600, timezone.utc)
        db.executemany('INSERT INTO bars VALUES(?,?,?)',
            ((f'S{i}USDT', (first-timedelta(hours=hour)).isoformat(), '{}')
             for i in range(30) for hour in range(1, 1440)))
        db.commit()
        module.advance(db, Reader(), 7200000)
        assert db.execute('SELECT count(*) FROM bars').fetchone()[0] == 43200
        assert all(count == 1440 for count, in db.execute('SELECT count(*) FROM bars GROUP BY symbol'))
        earliest = (first-timedelta(hours=1439)).isoformat()
        assert db.execute('SELECT count(*) FROM bars WHERE closed_at=?', (earliest,)).fetchone()[0] == 0


def test_partial_symbol_commit_resumes_only_unfinished_symbols():
    class Interrupted(Reader):
        def request(self, *args, **kwargs):
            if len(self.calls) == 7:
                raise OSError('connection interrupted')
            return super().request(*args, **kwargs)

    with database() as db:
        first = Interrupted()
        with pytest.raises(OSError, match='connection interrupted'):
            module.advance(db, first, 7200000)
        second = Reader()
        assert module.advance(db, second, 7200000)['new_bars'] == 23
        assert len(second.calls) == 23
        assert not ({p['symbol'] for p in first.calls} & {p['symbol'] for p in second.calls})
        assert db.execute('SELECT count(*) FROM bars').fetchone()[0] == 60


def test_missing_page_does_not_advance_or_prune_symbol():
    class Missing(Reader):
        def request(self, *args, **kwargs):
            super().request(*args, **kwargs)
            return []

    with database() as db:
        before = db.execute('SELECT * FROM bars ORDER BY symbol').fetchall()
        with pytest.raises(ValueError, match='BAR_SEQUENCE_GAP'):
            module.advance(db, Missing(), 7200000)
        assert db.execute('SELECT * FROM bars ORDER BY symbol').fetchall() == before
