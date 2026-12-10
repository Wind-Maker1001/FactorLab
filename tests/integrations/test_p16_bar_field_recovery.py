from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from pathlib import Path
import json

import pytest

from factorlab.errors import DataQualityError
from factorlab.integrations.binance_futures_trading.demo_instance_host import DemoInstanceHost
from factorlab.integrations.binance_futures_trading.demo_market_feed import SOURCE
from factorlab.strategies.identity import content_identity
from factorlab.trading.storage import PaperStore, decode, dumps
from factorlab.trading.strategy import ClosedBar


def host_for(store, now):
    host = object.__new__(DemoInstanceHost)
    host._completed_bar_field_scans = {}
    host.owner = SimpleNamespace(execution=SimpleNamespace(store=store))
    host.session = SimpleNamespace(_now=lambda: now)
    return host


def test_pending_legacy_attempt_restart_atomic_recovery_and_duplicate(tmp_path, monkeypatch):
    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    end = start + timedelta(hours=2)
    original = ClosedBar('DOGEUSDT', start, start + timedelta(hours=1),
                         *[Decimal(1)]*5, 3600, SOURCE)
    bars = [replace(original, opened_at=start + timedelta(hours=i),
                    closed_at=start + timedelta(hours=i+1)) for i in range(2)]
    path = tmp_path / 'repair.sqlite3'
    store = PaperStore(path)
    store.db.execute('CREATE TABLE demo_instance_bars(symbol,interval_seconds,closed_at,payload)')
    store.db.execute('CREATE TABLE demo_instance_bar_revisions(symbol,interval_seconds,closed_at,identity,payload)')
    old = []
    with store.transaction():
        for bar in bars:
            payload = asdict(bar)
            store.db.execute('INSERT INTO demo_instance_bars VALUES(?,?,?,?)',
                             (bar.symbol, 3600, bar.closed_at.isoformat(), dumps(payload)))
            receipt = 'bar-field-acquisition:' + content_identity((bar.symbol, 3600, ['quote_volume'], payload))
            store.record_metadata(receipt, dict(after=round(bar.opened_at.timestamp()*1000), limit=1))
            old.append(receipt)
    host = host_for(store, end)
    request = host._bar_field_request('DOGEUSDT', 3600, ['quote_volume'], [(start, end)])
    assert request[:2] == (round(start.timestamp()*1000), 2)
    host._complete_bar_field_request('DOGEUSDT', 3600, ['quote_volume'], request, None)
    assert all(store.event_payload(receipt) is None for receipt in request[2])
    completed = [replace(bar, quote_volume=Decimal(20)) for bar in bars]
    real_record = store.record_metadata
    def interrupted(receipt, value):
        real_record(receipt, value)
        raise ConnectionError('process interrupted before commit')
    with monkeypatch.context() as patch:
        patch.setattr(store, 'record_metadata', interrupted)
        with pytest.raises(ConnectionError):
            host._complete_bar_field_request('DOGEUSDT', 3600, ['quote_volume'], request, completed)
    assert host._bar_field_request('DOGEUSDT', 3600, ['quote_volume'], [(start, end)]) == request
    assert all(store.event_payload(receipt) is None for receipt in request[2])
    store.close()
    store = PaperStore(path)
    try:
        host = host_for(store, end)
        assert host._bar_field_request('DOGEUSDT', 3600, ['quote_volume'], [(start, end)]) == request
        for _ in range(2):
            host._complete_bar_field_request('DOGEUSDT', 3600, ['quote_volume'], request, completed)
        assert host._bar_field_request('DOGEUSDT', 3600, ['quote_volume'], [(start, end)]) is None
        assert all(store.event_payload(receipt) is not None for receipt in old + list(request[2]))
        assert store.db.execute('SELECT count(*) FROM demo_instance_bar_revisions').fetchone()[0] == 0
        with pytest.raises(DataQualityError, match='request mismatch'):
            host._complete_bar_field_request('DOGEUSDT', 3600, ['quote_volume'], request,
                                             [replace(completed[0], symbol='XRPUSDT')])
    finally:
        store.close()


def test_completed_field_scan_reuses_only_unchanged_committed_window(tmp_path):
    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    end = start + timedelta(hours=2)
    bar = ClosedBar('DOGEUSDT', start, start + timedelta(hours=1),
                    *[Decimal(1)]*5, 3600, SOURCE, quote_volume=Decimal(20))
    store = PaperStore(tmp_path / 'scan.sqlite3')
    store.db.execute('CREATE TABLE demo_instance_bars(symbol,interval_seconds,closed_at,payload)')
    store.db.execute('CREATE TABLE demo_instance_bar_revisions(symbol,interval_seconds,closed_at,identity,payload)')
    host = host_for(store, end)
    scans = []
    store.db.set_trace_callback(lambda sql: scans.append(sql) if 'json_each' in sql else None)
    try:
        host.freeze_bar(bar)
        assert host._bar_field_request(bar.symbol, 3600, ['quote_volume'], [(start, end)]) is None
        assert len(scans) == 1
        assert host._bar_field_request(bar.symbol, 3600, ['quote_volume'], [(start, end)]) is None
        assert len(scans) == 1
        missing = replace(bar, opened_at=bar.closed_at, closed_at=end, quote_volume=None)
        host.freeze_bar(missing)
        request = host._bar_field_request(bar.symbol, 3600, ['quote_volume'], [(start, end)])
        assert request[:2] == (round(bar.closed_at.timestamp()*1000), 1)
        host._complete_bar_field_request(bar.symbol, 3600, ['quote_volume'], request, [])
        assert host._bar_field_request(bar.symbol, 3600, ['quote_volume'], [(start, end)]) is None
        count = len(scans)
        assert host._bar_field_request(bar.symbol, 3600, ['quote_volume'], [(start, end)]) is None
        assert len(scans) == count
        with store.transaction():
            assert host._bar_field_request(bar.symbol, 3600, ['quote_volume'], [(start, end)]) is None
        assert len(scans) == count + 1
        assert host._bar_field_request(bar.symbol, 3600, ['quote_volume'], [(start, bar.closed_at)]) is None
        assert len(scans) == count + 2
        assert host._bar_field_request(bar.symbol, 3600, ['received_at'], [(start, end)]) is not None
        assert len(scans) == count + 3
    finally:
        store.close()


@pytest.mark.parametrize('quote_volume', [Decimal(12), Decimal(25)])
def test_conflict_requires_receipt_and_revision_without_mutation(tmp_path, quote_volume):
    start = datetime(2024, 1, 1, tzinfo=timezone.utc)
    bar = ClosedBar('SYNTHUSDT', start, start + timedelta(hours=1),
                    *[Decimal(1)]*5, 3600, SOURCE)
    original = asdict(bar)
    revision = asdict(replace(bar, close=Decimal('1.1'), high=Decimal('1.2'),
                             quote_volume=quote_volume))
    receipt_id = 'bar-field-acquisition-v2:' + content_identity(
        (bar.symbol, 3600, ['quote_volume'], original))
    acquisition = dict(symbol=bar.symbol, interval_seconds=3600,
        after=round(start.timestamp()*1000), limit=1, fields=['quote_volume'],
        status='RETURNED', result=dict(opened_at=start, closed_at=bar.closed_at,
                                      fields=dict(quote_volume=quote_volume)))
    record = dict(original=json.loads(dumps(original)), receipt_id=receipt_id,
        receipt=json.loads(dumps(acquisition)),
        revisions=[json.loads(dumps(dict(original=original, revision=revision)))])
    store = PaperStore(tmp_path / 'conflict.sqlite3')
    try:
        store.db.execute('CREATE TABLE demo_instance_bar_revisions('
                         'symbol,interval_seconds,closed_at,identity,payload)')
        host = host_for(store, original['closed_at'])
        fields = ['quote_volume']
        assert original.get('quote_volume') is None
        assert record['receipt_id'] == 'bar-field-acquisition-v2:' + content_identity(
            (original['symbol'], original['interval_seconds'], fields, original))
        assert not host.historical_bar_field_unavailable(original, fields, 'quote_volume')
        store.record_metadata(record['receipt_id'], decode(record['receipt']))
        assert not host.historical_bar_field_unavailable(original, fields, 'quote_volume')
        for index, encoded in enumerate(record['revisions']):
            store.db.execute('INSERT INTO demo_instance_bar_revisions VALUES(?,?,?,?,?)',
                (original['symbol'], original['interval_seconds'],
                 original['closed_at'].isoformat(), str(index), dumps(decode(encoded))))
        before = store.db.execute('SELECT payload FROM demo_instance_bar_revisions').fetchall()
        receipt = store.event_payload(record['receipt_id'])
        for _ in range(2):
            assert host.historical_bar_field_unavailable(original, fields, 'quote_volume')
        assert store.db.execute('SELECT payload FROM demo_instance_bar_revisions').fetchall() == before
        assert store.event_payload(record['receipt_id']) == receipt
        assert original == decode(record['original'])
    finally:
        store.close()


def test_official_empty_result_is_durable_without_fabricating_fields(tmp_path):
    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    with_store = PaperStore(tmp_path / 'empty.sqlite3')
    try:
        host = host_for(with_store, start)
        request = (round(start.timestamp()*1000), 1, ('confirmed-empty',))
        host._complete_bar_field_request('DOGEUSDT', 3600, ['quote_volume'], request, [])
        assert 'NO_DATA' in with_store.event_payload('confirmed-empty')
    finally:
        with_store.close()
