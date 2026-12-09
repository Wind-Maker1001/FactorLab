from datetime import datetime, timezone
import json
from types import SimpleNamespace
import sqlite3

import pytest

from factorlab.integrations.binance_futures_trading.tradfi_cloud import ObservationLedger, account_projection, health


def sample(at, error=None):
    return {'observed_at': at, 'market_error': error, 'quotes': {},
            'execution_status': 'AWAITING_SHARED_ACCOUNT_EXECUTION_INTERFACE'}


def test_ledger_restarts_and_disconnect_recovery_are_durable(tmp_path):
    ledger = ObservationLedger(tmp_path)
    ledger.record(sample('2026-11-24T15:00:00+00:00'))
    ledger.record(sample('2026-11-24T15:00:30+00:00', 'TimeoutError'))
    ledger.close()
    restarted = ObservationLedger(tmp_path)
    restarted.record(sample('2026-11-24T15:01:00+00:00', 'TimeoutError'))
    restarted.record(sample('2026-11-24T15:01:30+00:00'))
    restarted.close()
    health = json.loads((tmp_path / 'tradfi-health.json').read_text())
    assert (health['starts'], health['disconnects'], health['recoveries']) == (2, 1, 1)
    report = json.loads((tmp_path / 'daily-2026-11-24.json').read_text())
    assert report['samples'] == 4
    assert report['market_failure_samples'] == 2
    assert report['stock_reference_return'] is None
    assert report['execution_cost'] is None


def reference_summary(db):
    return db.execute('''SELECT day,count(*),min(observed_at),
        sum(json_extract(payload,'$.market_error') IS NOT NULL)
        FROM samples GROUP BY day ORDER BY day''').fetchall()


def test_summary_backfill_restart_out_of_order_and_rebuild(tmp_path):
    db = sqlite3.connect(tmp_path / 'observations.sqlite3')
    db.execute('CREATE TABLE samples (observed_at TEXT PRIMARY KEY, day TEXT NOT NULL, payload TEXT NOT NULL)')
    old = sample('2026-11-24T04:59:00+00:00', 'TimeoutError')
    old['receipts'] = [{'status': 'OLD'}]
    db.execute('INSERT INTO samples VALUES (?,?,?)',
               (old['observed_at'], '2026-11-23', json.dumps(old)))
    db.commit()
    db.close()
    ledger = ObservationLedger(tmp_path)
    assert ledger.observation(old['observed_at']) == old
    for at in ('2026-11-25T05:00:00+00:00', '2026-11-24T05:00:00+00:00',
               '2026-11-23T05:00:00+00:00'):
        ledger.record(sample(at))
    expected = reference_summary(ledger.db)
    assert ledger.db.execute('SELECT * FROM daily_summary ORDER BY day').fetchall() == expected
    ledger.rebuild_summary()
    assert ledger.db.execute('SELECT * FROM daily_summary ORDER BY day').fetchall() == expected
    ledger.close()
    ledger = ObservationLedger(tmp_path)
    assert ledger.db.execute('SELECT * FROM daily_summary ORDER BY day').fetchall() == expected
    # Recover a committed raw sample beyond the durable derived watermark.
    raw = sample('2026-11-26T05:00:00+00:00', 'error')
    ledger.db.execute('INSERT INTO samples VALUES (?,?,?)',
                      (raw['observed_at'], '2026-11-26', json.dumps(raw)))
    ledger.db.commit()
    ledger.close()
    ledger = ObservationLedger(tmp_path)
    assert ledger.db.execute('SELECT * FROM daily_summary ORDER BY day').fetchall() == reference_summary(ledger.db)
    ledger.close()


def test_interrupted_initial_backfill_is_atomic_and_restartable(tmp_path, monkeypatch):
    db = sqlite3.connect(tmp_path / 'observations.sqlite3')
    db.execute('CREATE TABLE samples (observed_at TEXT PRIMARY KEY, day TEXT NOT NULL, payload TEXT NOT NULL)')
    for minute in range(3):
        value = sample(f'2026-11-24T15:0{minute}:00+00:00', 'error' if minute == 1 else None)
        db.execute('INSERT INTO samples VALUES (?,?,?)',
                   (value['observed_at'], '2026-11-24', json.dumps(value)))
    db.commit()
    db.close()
    update = ObservationLedger._update_summary
    connections = []

    def interrupted(self):
        connections.append(self.db)
        update(self)
        raise sqlite3.OperationalError('injected backfill interruption')

    with monkeypatch.context() as patch:
        patch.setattr(ObservationLedger, '_update_summary', interrupted)
        with pytest.raises(sqlite3.OperationalError, match='backfill interruption'):
            ObservationLedger(tmp_path)
    db = connections.pop()
    assert not db.in_transaction
    assert db.execute('SELECT count(*) FROM samples').fetchone()[0] == 3
    assert db.execute('SELECT * FROM daily_summary').fetchall() == []
    assert db.execute('SELECT * FROM summary_watermark').fetchall() == []
    db.close()
    ledger = ObservationLedger(tmp_path)
    assert ledger.db.execute('SELECT * FROM daily_summary ORDER BY day').fetchall() == reference_summary(ledger.db)
    assert ledger.db.execute('SELECT starts FROM lifecycle').fetchone()[0] == 1
    ledger.close()


def test_duplicate_and_interrupted_derived_update_roll_back_everything(tmp_path):
    ledger = ObservationLedger(tmp_path)
    at = '2026-11-24T15:00:00+00:00'
    ledger.record(sample(at))
    before = ledger.db.execute('SELECT * FROM lifecycle').fetchall()
    duplicate = sample(at, 'TimeoutError')
    duplicate['receipts'] = [{'status': 'NEW'}]
    with pytest.raises(sqlite3.IntegrityError):
        ledger.record(duplicate)
    assert ledger.db.execute('SELECT * FROM lifecycle').fetchall() == before
    assert ledger.db.execute('SELECT count(*) FROM receipt_sets').fetchone()[0] == 0
    ledger.db.execute("CREATE TEMP TRIGGER interrupt_summary BEFORE INSERT ON summary_watermark BEGIN SELECT RAISE(ABORT,'interrupt'); END")
    with pytest.raises(sqlite3.IntegrityError):
        ledger.record(sample('2026-11-24T15:01:00+00:00', 'error'))
    with pytest.raises(sqlite3.IntegrityError):
        ledger.rebuild_summary()
    assert ledger.db.execute('SELECT * FROM daily_summary ORDER BY day').fetchall() == reference_summary(ledger.db)
    assert ledger.db.execute('SELECT * FROM lifecycle').fetchall() == before
    ledger.close()


def test_receipt_sets_are_immutable_and_outputs_remain_inline(tmp_path):
    ledger = ObservationLedger(tmp_path)
    receipts = [{'task_id': 'one', 'status': 'COMPLETED', 'nested': {'value': 1}}]
    for minute in range(2):
        value = sample(f'2026-11-24T15:0{minute}:00+00:00')
        value['receipts'] = receipts
        ledger.record(value)
    reordered = sample('2026-11-24T15:01:30+00:00')
    reordered['receipts'] = [{'nested': {'value': 1}, 'status': 'COMPLETED', 'task_id': 'one'}]
    ledger.record(reordered)
    assert ledger.db.execute('SELECT count(*) FROM receipt_sets').fetchone()[0] == 1
    receipts[0]['nested']['value'] = 2
    value = sample('2026-11-24T15:02:00+00:00')
    value['receipts'] = receipts
    ledger.record(value)
    assert ledger.db.execute('SELECT count(*) FROM receipt_sets').fetchone()[0] == 2
    assert ledger.observation('2026-11-24T15:00:00+00:00')['receipts'][0]['nested']['value'] == 1
    assert json.loads((tmp_path / 'tradfi-health.json').read_text())['receipts'] == receipts
    assert json.loads((tmp_path / 'daily-2026-11-24.json').read_text())['last']['receipts'] == receipts
    digest = json.loads(ledger.db.execute('SELECT payload FROM samples WHERE observed_at=?',
        ('2026-11-24T15:00:00+00:00',)).fetchone()[0])['receipt_set_sha256']
    ledger.db.execute('UPDATE receipt_sets SET payload=? WHERE digest=?', ('[]', digest))
    with pytest.raises(ValueError, match='SHA-256 mismatch'):
        ledger.observation('2026-11-24T15:00:00+00:00')
    ledger.close()


def test_account_projection_suppresses_stale_financials(tmp_path):
    now = datetime(2026, 11, 24, 15, tzinfo=timezone.utc)
    path = tmp_path / 'cloud-health.json'
    health = {'heartbeat_at': now.timestamp() - 1, 'account_recovered': True,
              'account_age_seconds': 0, 'status': 'RUNNING', 'mode': 'EXECUTE',
              'equity': '5000', 'nav_usdt': '5000', 'positions': []}
    path.write_text(json.dumps(health))
    assert account_projection(path, now)['nav_usdt'] == '5000'
    health['account_age_seconds'] = 100
    path.write_text(json.dumps(health))
    result = account_projection(path, now)
    assert not result['fresh']
    assert result['nav_usdt'] is None
    assert result['positions'] is None


def test_budget_pause_retains_reason_and_only_fresh_nav_in_durable_observation(tmp_path):
    now = datetime(2026, 11, 24, 15, tzinfo=timezone.utc)
    path = tmp_path / 'cloud-health.json'
    owner = {'heartbeat_at': now.timestamp() - 1, 'account_recovered': True,
             'account_age_seconds': 0, 'status': 'PAUSED',
             'reason': 'global Demo trading budget exhausted', 'mode': 'EXECUTE',
             'nav_usdt': '4999.32325687', 'positions': []}
    path.write_text(json.dumps(owner))
    ledger = ObservationLedger(tmp_path)
    snapshot = sample(now.isoformat())
    snapshot['account'] = account_projection(path, now)
    ledger.record(snapshot)
    stored = json.loads(ledger.db.execute('SELECT payload FROM samples').fetchone()[0])
    assert stored['account']['fresh']
    assert stored['account']['nav_usdt'] == owner['nav_usdt']
    assert stored['account']['reason'] == owner['reason']
    owner['account_age_seconds'] = 100
    path.write_text(json.dumps(owner))
    stale = account_projection(path, now)
    assert stale['reason'] == owner['reason']
    assert not stale['fresh']
    assert stale['nav_usdt'] is None
    ledger.close()


def test_monitor_does_not_trust_cached_quote_fresh_flag(tmp_path):
    now = datetime(2026, 11, 24, 15, tzinfo=timezone.utc)
    snapshot = {'observed_at': now.isoformat(), 'market_error': None,
                'quotes': {'QQQUSDT': {'time': (now.timestamp() - 100) * 1000, 'fresh': True}},
                'mode': 'READ_ONLY_SIGNAL_OBSERVER', 'execution_status': 'AWAITING_SHARED_ACCOUNT_EXECUTION_INTERFACE',
                'target_status': 'NO_STRATEGY_CONFIGURED'}
    (tmp_path / 'tradfi-health.json').write_text(json.dumps(snapshot))
    assert not health(tmp_path, now)['healthy']


def test_missing_owner_health_is_explicit(tmp_path):
    result = account_projection(tmp_path / 'absent', datetime.now(timezone.utc))
    assert result == {'fresh': False, 'reason': 'EXECUTE_HEALTH_MISSING'}


def test_observer_recovers_after_truncated_public_json(tmp_path, monkeypatch):
    import factorlab.integrations.binance_futures_trading.tradfi_cloud as module
    import threading

    stop = threading.Event()
    monkeypatch.setattr(module.signal, 'signal', lambda *_: None)
    monkeypatch.setattr(module.threading, 'Event', lambda: stop)
    outcomes = iter([json.JSONDecodeError('truncated response', '{', 1), {'symbol': 'QQQUSDT',
        'bidPrice': '1', 'bidQty': '2', 'askPrice': '2', 'askQty': '3',
        'time': datetime.now(timezone.utc).timestamp() * 1000}])

    def request(*_):
        result = next(outcomes)
        if isinstance(result, Exception):
            raise result
        stop.set()
        return result

    monkeypatch.setattr(module, 'public_get', request)
    monkeypatch.setattr(stop, 'wait', lambda _: False)
    module.run(SimpleNamespace(state_root=tmp_path, task_db=None, task_config=None,
                              symbols=['QQQUSDT'], execute_health=tmp_path / 'absent',
                              acceptance_task_id=None, poll_seconds=1))
    result = json.loads((tmp_path / 'tradfi-health.json').read_text())
    assert (result['disconnects'], result['recoveries']) == (1, 1)
    assert result['market_error'] is None
    assert result['quotes']['QQQUSDT']['bidPrice'] == '1'
    assert result['account'] == {'fresh': False, 'reason': 'EXECUTE_HEALTH_MISSING'}
    report = json.loads(next(tmp_path.glob('daily-*.json')).read_text())
    assert report['samples'] == 2
    assert report['market_failure_samples'] == 1
