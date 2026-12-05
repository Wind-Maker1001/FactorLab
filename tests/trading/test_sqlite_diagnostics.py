import json
import socket
import sqlite3

import pytest

from factorlab.trading.storage import PaperStore


class TransactionDB:
    def __init__(self, phase, primary, cleanup):
        self.phase = phase
        self.primary = primary
        self.cleanup = cleanup
        self.operations = []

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
        store._records_loaded = True
        expected = cleanup if rollback_fails and phase != 'BEGIN IMMEDIATE' else primary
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
        if phase != 'BEGIN IMMEDIATE' and not rollback_fails:
            assert store._cached_payload is None and store._cached_state is None
            assert store._record_cache == {} and not store._records_loaded
        else:
            assert store._record_cache == {'order': 'cached'}
        assert store.transaction_count == (phase != 'BEGIN IMMEDIATE')
        assert store.commit_count == (phase == 'COMMIT')
