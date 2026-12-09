import json
import socket
import sqlite3

import pytest

from factorlab.trading.storage import PaperStore


def test_alpaca_commit_busy_rolls_back_and_recovers(tmp_path):
    from factorlab.integrations.alpaca.storage import AlpacaStore

    path = tmp_path / 'orders.db'
    store = AlpacaStore(path)
    reader = sqlite3.connect(path, isolation_level=None)
    store.db.execute('PRAGMA busy_timeout=0')
    try:
        reader.execute('BEGIN')
        reader.execute('SELECT * FROM alpaca_meta').fetchall()
        with pytest.raises(sqlite3.OperationalError) as caught:
            with store.transaction():
                store.put('attempt', {'posted': False})
        assert caught.value.sqlite_errorcode & 0xff == sqlite3.SQLITE_BUSY
        assert not store.db.in_transaction
        reader.execute('ROLLBACK')
        assert store.get('attempt') is None
        with store.transaction():
            store.put('attempt', {'posted': False})
    finally:
        reader.close()
        store.close()
    restored = AlpacaStore(path)
    try:
        assert restored.get('attempt') == {'posted': False}
    finally:
        restored.close()


def test_alpaca_begin_busy_does_not_enter_submission_body(tmp_path):
    from factorlab.integrations.alpaca.storage import AlpacaStore

    path = tmp_path / 'begin.db'
    store = AlpacaStore(path)
    blocker = sqlite3.connect(path, isolation_level=None)
    store.db.execute('PRAGMA busy_timeout=0')
    posted = []
    try:
        blocker.execute('BEGIN IMMEDIATE')
        with pytest.raises(sqlite3.OperationalError) as caught:
            with store.transaction():
                posted.append(True)
        assert caught.value.sqlite_errorcode & 0xff == sqlite3.SQLITE_BUSY
        assert not store.db.in_transaction
        assert posted == []
        blocker.execute('ROLLBACK')
        with store.transaction():
            store.put('recovered', True)
    finally:
        blocker.close()
        store.close()


class TransactionDB:
    def __init__(self, phase, primary, cleanup):
        self.phase = phase
        self.primary = primary
        self.cleanup = cleanup
        self.operations = []
        self.in_transaction = phase != 'BEGIN IMMEDIATE'

    def execute(self, statement):
        self.operations.append(statement)
        if statement == self.phase:
            raise self.primary
        if statement == 'ROLLBACK' and self.cleanup is not None:
            raise self.cleanup


@pytest.mark.skipif(not hasattr(socket, 'MSG_DONTWAIT'), reason='Linux datagram diagnostics')
@pytest.mark.parametrize('phase', ['BEGIN IMMEDIATE', 'BODY', 'COMMIT'])
@pytest.mark.parametrize('rollback_fails', [False, True])
def test_transaction_diagnostic_preserves_failure_and_incremental_cache(phase, rollback_fails):
    primary = sqlite3.OperationalError('SECRET SQL /private/account')
    primary.sqlite_errorcode = sqlite3.SQLITE_BUSY
    primary.sqlite_errorname = 'SQLITE_BUSY'
    cleanup = sqlite3.OperationalError('SECRET cleanup') if rollback_fails else None
    if cleanup is not None:
        cleanup.sqlite_errorcode = sqlite3.SQLITE_IOERR
        cleanup.sqlite_errorname = 'SQLITE_IOERR'
    sender, receiver = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
    with sender, receiver:
        receiver.settimeout(1)
        store = PaperStore.__new__(PaperStore)
        store.db = TransactionDB(phase, primary, cleanup)
        store.diagnostic_sink = sender
        store.diagnostic_role = 'controller'
        store.commit_seconds = 0.
        store.commit_count = store.transaction_count = 0
        store._cached_payload = store._cached_state = 'cached'
        store._record_cache = {'order': 'cached'}
        store._encoded_orders_json = {'order': 'cached'}
        store._encoded_confirmations_json = {'confirmation': 'cached'}
        store._encoded_funding_json = {'funding': 'cached'}
        store._records_loaded = True
        expected = primary
        with pytest.raises(sqlite3.OperationalError) as caught:
            with store.transaction():
                store.db.operations.append('BODY')
                if phase == 'BODY':
                    raise primary
        assert caught.value is expected
        raw = receiver.recv(4096)
        assert b'SECRET' not in raw and b'/private' not in raw
        event = json.loads(raw)
        assert event['role'] == 'controller'
        assert event['phase'] == ('BEGIN' if phase == 'BEGIN IMMEDIATE' else phase)
        assert event['primary'][0]['code'] == sqlite3.SQLITE_BUSY
        if rollback_fails and phase != 'BEGIN IMMEDIATE':
            assert event['cleanup'][0]['code'] == sqlite3.SQLITE_IOERR
        else:
            assert event['cleanup'] == []
        if phase != 'BEGIN IMMEDIATE':
            assert store._cached_payload is None and store._cached_state is None
            assert store._record_cache == {} and not store._records_loaded
            assert store._encoded_orders_json == {}
            assert store._encoded_confirmations_json == {}
            assert store._encoded_funding_json == {}
        else:
            assert store._record_cache == {'order': 'cached'}
            assert store._encoded_orders_json == {'order': 'cached'}
            assert store._encoded_confirmations_json == {'confirmation': 'cached'}
            assert store._encoded_funding_json == {'funding': 'cached'}
        assert store.transaction_count == (phase != 'BEGIN IMMEDIATE')
        assert store.commit_count == (phase == 'COMMIT')
