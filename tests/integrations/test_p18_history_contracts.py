from datetime import datetime, timedelta, timezone
from time import monotonic
from types import SimpleNamespace
import sqlite3

import pytest

from factorlab.integrations.binance_futures_trading.demo_bar_acquisition import BarAcquisition
from factorlab.integrations.binance_futures_trading.demo_history_warmup import DemoHistoryWarmup
from factorlab.trading.storage import PaperStore, dumps


@pytest.mark.parametrize('known_minutes,expected', [(30, 1), (60, 1), (0, 0), (90, 0)])
@pytest.mark.parametrize('legacy_batch', [False, True])
def test_forecast_warmup_uses_knowledge_time_not_future_settlement(known_minutes, expected, legacy_batch):
    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    end = start + timedelta(hours=1)
    known = start + timedelta(minutes=known_minutes)
    settlement = end + timedelta(hours=3)
    with sqlite3.connect(':memory:') as db:
        db.execute('CREATE TABLE demo_instance_inputs(instance_id,package_id,event_id,payload)')
        db.execute('CREATE TABLE demo_strategy_observations(symbol,kind,observed_at,payload)')
        observation = dict(observed_at=known, effective_at=settlement, source='official',
                           payload=dict(exchange_observed_at=known - timedelta(seconds=1),
                                        next_settlement_at=settlement))
        db.execute('INSERT INTO demo_strategy_observations VALUES(?,?,?,?)',
                   ('A', 'funding_forecast', known.isoformat(), dumps(observation)))
        delivered = []
        runtime = SimpleNamespace(package_id='package', strategy=SimpleNamespace(spec=SimpleNamespace(
            symbols=['A'], data=dict(data_types=['closed_bar', 'funding_forecast'], history_limit=1))))
        host = SimpleNamespace(owner=SimpleNamespace(execution=SimpleNamespace(
            store=SimpleNamespace(db=db, transaction=lambda: db))), instance_status={},
            deliver=lambda _, event: delivered.append(event) or {})
        warmup = DemoHistoryWarmup(host)
        event = dict(event_id='warmup:original', event_time=end + timedelta(days=1), historical=True)
        if legacy_batch:
            db.execute('INSERT INTO demo_history_warmup_batches VALUES(?,?,?,?,?,?,?)',
                       ('one', 'package', event['event_id'], dumps(event), 1, 0, 0))
            expected = 0
        assert warmup._supplemental('one', runtime, event, start, end, monotonic() + 5)
        assert len(delivered) == expected
        if expected:
            assert delivered[0]['symbols']['A']['history']['funding_forecast'] == [observation]
            assert delivered[0]['historical'] is True
        assert warmup._supplemental('one', runtime, event, start, end, monotonic() + 5)
        assert len(delivered) == expected


def test_empty_gap_backoff_survives_restart_and_is_scoped(tmp_path):
    at = datetime(2026, 12, 1, tzinfo=timezone.utc)
    path = tmp_path / 'controller.sqlite3'
    store = PaperStore(path)
    acquisition = BarAcquisition(store)
    assert acquisition.ready('A', 3600, 1000, 2, at)
    acquisition.complete('A', 3600, 1000, 2, at, 'EMPTY')
    assert not acquisition.ready('A', 3600, 1000, 2, at + timedelta(seconds=59))
    assert acquisition.ready('B', 3600, 1000, 2, at)
    assert acquisition.ready('A', 3600, 2000, 2, at)
    assert acquisition.ready('A', 60, 1000, 2, at)
    previous = acquisition.status('A', 3600)
    store.close()
    store = PaperStore(path)
    try:
        acquisition = BarAcquisition(store)
        assert acquisition.status('A', 3600) == previous
        for delay in (120, 240, 480, 900, 900):
            at = datetime.fromisoformat(acquisition.status('A', 3600)['next_attempt_at'])
            assert acquisition.ready('A', 3600, 1000, 2, at)
            acquisition.complete('A', 3600, 1000, 2, at, 'TimeoutError')
            state = acquisition.status('A', 3600)
            assert datetime.fromisoformat(state['next_attempt_at']) == at + timedelta(seconds=delay)
        acquisition.complete('B', 3600, 3000, 1, at, 'EMPTY')
        acquisition.complete('A', 3600, 1000, 2, at, 'RETURNED')
        assert acquisition.status('A', 3600) is None
        assert acquisition.status('B', 3600)['last_outcome'] == 'EMPTY'
        assert acquisition.ready('A', 3600, 1000, 2, at)
    finally:
        store.close()
