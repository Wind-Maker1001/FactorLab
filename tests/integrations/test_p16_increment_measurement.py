"""Incremental acquisition must honor persisted cursors and bounded retention."""
from datetime import datetime, timezone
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
