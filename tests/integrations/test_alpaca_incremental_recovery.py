"""Synthetic retained-history, migration and recovery interruption contracts."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import sqlite3

import pytest

from factorlab.integrations.alpaca import AlpacaAdapter, AlpacaConfig, AlpacaStore, PaperHTTP
from factorlab.integrations.alpaca.models import instant
from test_alpaca_execution import Official, order

NOW = datetime(2026, 12, 10, 15, tzinfo=timezone.utc)


def fill(key, at='2020-01-01T12:00:00Z', quantity='0.1'):
    return {'id': 'fill-' + key, 'order_id': 'exchange-' + key, 'transaction_time': at,
            'qty': quantity, 'price': '100', 'symbol': 'AAPL', 'side': 'buy'}


class History(Official):
    def __init__(self):
        super().__init__()
        self.requests = []
        self.returned = 0

    def __call__(self, method, path, params, body):
        self.requests.append((method, path, deepcopy(params)))
        if path == '/v2/account/activities/FILL':
            rows = sorted(self.activities, key=lambda row: (instant(row['transaction_time']), row['id']))
            if params.get('after'):
                rows = [row for row in rows if instant(row['transaction_time']) > instant(params['after'])]
            if params.get('until'):
                rows = [row for row in rows if instant(row['transaction_time']) < instant(params['until'])]
            if params.get('page_token'):
                position = next(i for i, row in enumerate(rows) if row['id'] == params['page_token'])
                rows = rows[position + 1:]
            rows = rows[:params['page_size']]
            self.returned += len(rows)
            return 200, deepcopy(rows)
        if path == '/v2/orders' and method == 'GET':
            rows = list(self.orders.values())
            if params.get('status') == 'open':
                rows = [row for row in rows if row['status'] not in {'filled', 'canceled', 'expired', 'rejected'}]
            if params.get('after'):
                rows = [row for row in rows if instant(row['submitted_at']) > instant(params['after'])]
            if params.get('until'):
                rows = [row for row in rows if instant(row['submitted_at']) < instant(params['until'])]
            rows.sort(key=lambda row: row['submitted_at'], reverse=True)
            self.returned += min(len(rows), params['limit'])
            return 200, deepcopy(rows[:params['limit']])
        if path.startswith('/v2/orders/'):
            row = next(row for row in self.orders.values() if row['id'] == path.rsplit('/', 1)[1])
            return 200, deepcopy(row)
        return super().__call__(method, path, params, body)


def make(path, transport, **kwargs):
    return AlpacaAdapter(PaperHTTP(AlpacaConfig('offline', 'offline'), transport=transport), path,
                         clock=lambda: NOW, **kwargs)


def seed(official, count):
    for i in range(count):
        key = f'{i:06d}'
        at = (datetime(2020, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=i)).isoformat()
        row = order(key, filled='0.1', average='100', status='filled', time=at)
        row.update(created_at=at, submitted_at=at)
        official.orders[key] = row
        official.activities.append(fill(key, at))


def test_repeated_poll_and_restart_only_bounded_history_page(tmp_path):
    official = History()
    seed(official, 201)
    path = tmp_path / 'account.sqlite'
    a = make(path, official)
    assert a.recover().reconciled
    assert a.store.get('priced-event:000000') is None
    for _ in range(4):
        official.requests.clear()
        official.returned = 0
        assert a.recover().reconciled
        assert official.returned <= 100
        assert len(official.requests) < 10
    a.close()
    a = make(path, official)
    official.returned = 0
    assert a.recover().reconciled
    assert official.returned <= 100
    assert a.query_order('000000').fill_price == Decimal(100)
    assert a.query_order('000000').fill_price is None
    a.close()


def test_same_timestamp_page_boundary_and_late_terminal_history(tmp_path):
    official = History()
    seed(official, 201)
    for row in official.activities:
        row['transaction_time'] = '2020-01-01T00:00:00Z'
    a = make(tmp_path / 'account.sqlite', official)
    assert a.recover().reconciled
    # Preserve immutable intent: a separate closed partially-filled order can gain a late fill.
    key = 'late'
    row = order(key, qty='1', filled='0', status='canceled')
    row.update(submitted_at='2019-01-01T00:00:00Z', created_at='2019-01-01T00:00:00Z')
    official.orders[key] = row
    a._apply(row, activities=(), emit=False)
    a.store.mark_reconciled(key, True)
    row.update(filled_qty='0.1', filled_avg_price='100', updated_at='2026-12-10T14:00:00Z')
    official.activities.append(fill(key, '2019-01-01T00:00:00Z'))
    for _ in range(5):
        a.recover()
    assert a.store.activity_totals(row['id']) == (Decimal('.1'), Decimal(10))
    assert a.store.order(key)[1]['filled_qty'] == '0.1'
    assert a.store.get('priced-event:late') is None
    assert a.query_order(key).fill_price == Decimal(100)
    a.close()


def test_historical_sweep_keeps_progress_across_every_page_restart(tmp_path):
    official = History()
    seed(official, 301)
    path = tmp_path / 'account.sqlite'
    a = make(path, official)
    a.recover()
    a.close()
    tokens = []
    for _ in range(4):
        official.requests.clear()
        a = make(path, official)
        assert a.recover().reconciled
        pages = [params for _, route, params in official.requests
                 if route.endswith('/activities/FILL') and not params.get('after')]
        assert len(pages) == 1
        tokens.append(pages[0].get('page_token'))
        a.close()
    assert tokens[0] is None
    assert len(set(tokens)) == 4


def test_terminal_average_correction_is_refreshed(tmp_path):
    official = History()
    seed(official, 1)
    path = tmp_path / 'account.sqlite'
    a = make(path, official)
    assert a.recover().reconciled
    row = official.orders['000000']
    stale = {**row, 'filled_avg_price': '99'}
    a.store.save_order('000000', stale)
    a.store.mark_reconciled('000000', False)
    assert a.recover().reconciled
    assert a.store.order('000000')[1]['filled_avg_price'] == '100'
    assert a.store.get('priced-event:000000') is None
    a.close()


def test_activity_and_checkpoint_rollback_then_replay(tmp_path):
    official = History()
    seed(official, 1)
    a = make(tmp_path / 'account.sqlite', official)
    original = a.store.put
    def interrupted(key, payload):
        if key == 'recovery-through':
            raise KeyboardInterrupt('injected checkpoint interruption')
        original(key, payload)
    a.store.put = interrupted
    with pytest.raises(KeyboardInterrupt):
        a._ingest_activities(until=NOW.isoformat(), checkpoint=NOW.isoformat())
    assert a.store.activities() == ()
    assert a.store.activity_totals('exchange-000000') == (Decimal(0), Decimal(0))
    a.store.put = original
    assert a.recover().reconciled
    assert len(a.store.activities()) == 1
    a.close()


def test_legacy_database_migration_and_indexed_exact_totals(tmp_path):
    path = tmp_path / 'old.sqlite'
    row = fill('old')
    with sqlite3.connect(path) as db:
        db.executescript('CREATE TABLE alpaca_meta(key TEXT PRIMARY KEY,payload TEXT NOT NULL);'
                         'CREATE TABLE alpaca_orders(client_id TEXT PRIMARY KEY,intent TEXT NOT NULL,payload TEXT,uncertain INTEGER NOT NULL,reservation TEXT NOT NULL);'
                         'CREATE TABLE alpaca_activities(id TEXT PRIMARY KEY,payload TEXT NOT NULL);')
        db.execute('INSERT INTO alpaca_activities VALUES (?,?)', (row['id'], json.dumps(row, sort_keys=True)))
    for _ in range(2):
        store = AlpacaStore(path)
        assert not store.activity(row)
        assert store.activity_totals(row['order_id']) == (Decimal('.1'), Decimal(10))
        assert store.activities(order_id=row['order_id']) == (row,)
        assert store.activities(start='2020-01-01T00:00:00Z', end='2020-01-02T00:00:00Z') == (row,)
        plan = str(store.db.execute('EXPLAIN QUERY PLAN SELECT payload FROM alpaca_activities WHERE order_id=?', (row['order_id'],)).fetchall())
        assert 'alpaca_activity_order' in plan
        assert store.db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        with pytest.raises(ValueError, match='identity changed'):
            store.activity({**row, 'price': '101'})
        store.close()


def test_concurrent_legacy_open_backfills_exactly_once(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier, local
    path = tmp_path / 'concurrent.sqlite'
    row = fill('one')
    with sqlite3.connect(path) as db:
        db.executescript('CREATE TABLE alpaca_meta(key TEXT PRIMARY KEY,payload TEXT NOT NULL);'
                         'CREATE TABLE alpaca_orders(client_id TEXT PRIMARY KEY,intent TEXT NOT NULL,payload TEXT,uncertain INTEGER NOT NULL,reservation TEXT NOT NULL);'
                         'CREATE TABLE alpaca_activities(id TEXT PRIMARY KEY,payload TEXT NOT NULL);')
        db.execute('INSERT INTO alpaca_activities VALUES (?,?)', (row['id'], json.dumps(row)))
    barrier, state = Barrier(2), local()
    get = AlpacaStore.get
    def concurrent_get(self, key):
        result = get(self, key)
        if key == 'indexed-recovery-v1' and not getattr(state, 'observed', False):
            state.observed = True
            barrier.wait(timeout=30)
        return result
    monkeypatch.setattr(AlpacaStore, 'get', concurrent_get)
    def open_store():
        store = AlpacaStore(path)
        result = store.activity_totals(row['order_id'])
        store.close()
        return result
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: open_store(), range(2)))
    assert results == [(Decimal('.1'), Decimal(10))] * 2


def _migration_process(path, entered, release):
    original = AlpacaStore._add_total
    def paused(self, row):
        original(self, row)
        entered.set()
        release.wait()
    AlpacaStore._add_total = paused
    AlpacaStore(path).close()


def test_external_process_termination_during_legacy_migration(tmp_path):
    from multiprocessing import get_context
    path = tmp_path / 'interrupted.sqlite'
    rows = [fill(str(i)) for i in range(201)]
    with sqlite3.connect(path) as db:
        db.executescript('CREATE TABLE alpaca_meta(key TEXT PRIMARY KEY,payload TEXT NOT NULL);'
                         'CREATE TABLE alpaca_orders(client_id TEXT PRIMARY KEY,intent TEXT NOT NULL,payload TEXT,uncertain INTEGER NOT NULL,reservation TEXT NOT NULL);'
                         'CREATE TABLE alpaca_activities(id TEXT PRIMARY KEY,payload TEXT NOT NULL);')
        db.executemany('INSERT INTO alpaca_activities VALUES (?,?)',
                       ((row['id'], json.dumps(row, sort_keys=True)) for row in rows))
    context = get_context('spawn')
    entered, release = context.Event(), context.Event()
    process = context.Process(target=_migration_process, args=(path, entered, release))
    process.start()
    try:
        assert entered.wait(30), 'migration never reached its uncommitted backfill'
        process.terminate()
        process.join(30)
        assert not process.is_alive()
        assert process.exitcode != 0
    finally:
        if process.is_alive():
            process.kill()
            process.join(30)
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT count(*) FROM alpaca_activities').fetchone()[0] == 201
        assert 'order_id' not in {row[1] for row in db.execute('PRAGMA table_info(alpaca_activities)')}
    store = AlpacaStore(path)
    assert store.get('indexed-recovery-v1') is True
    assert len(store.activities()) == 201
    for row in rows:
        assert store.activity_totals(row['order_id']) == (Decimal('.1'), Decimal(10))
    assert store.db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    store.close()


def test_old_open_order_fill_and_consumer_restart(tmp_path):
    official = History()
    row = order('old-open', qty='1', filled='0.1', average='100', status='partially_filled')
    row.update(submitted_at='2020-01-01T00:00:00Z')
    official.orders['old-open'] = row
    official.activities = [fill('old-open')]
    path = tmp_path / 'account.sqlite'
    a = make(path, official)
    assert a.recover().reconciled
    a.close()
    row.update(filled_qty='0.2')
    official.activities.append({**fill('old-open'), 'id': 'second-old-fill'})
    a = make(path, official)
    assert a.recover().reconciled
    assert a.query_order('old-open').fill_price == Decimal(100)
    assert a.query_order('old-open').fill_price is None
    a.close()
