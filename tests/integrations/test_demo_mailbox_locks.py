import os
import stat
import subprocess
import sys

import pytest

from factorlab.integrations.binance_futures_trading.tradfi_tasks import TaskMailbox


@pytest.mark.skipif(os.name == 'nt', reason='POSIX file permissions')
def test_mailbox_creates_private_database_with_public_umask(tmp_path):
    path = tmp_path / 'mailbox.sqlite3'
    previous = os.umask(0o022)
    try:
        mailbox = TaskMailbox(path)
        try:
            for file in tmp_path.iterdir():
                assert stat.S_IMODE(file.stat().st_mode) == 0o600
        finally:
            mailbox.close()
    finally:
        os.umask(previous)


@pytest.mark.skipif(os.name == 'nt', reason='POSIX SQLite file locks')
def test_reopening_mailbox_preserves_existing_sqlite_locks(tmp_path):
    probe = '''import sqlite3, sys
connection = sqlite3.connect(sys.argv[1], timeout=0)
connection.execute('PRAGMA locking_mode=EXCLUSIVE')
try:
    connection.execute('SELECT * FROM portfolio_tasks').fetchall()
except sqlite3.OperationalError as error:
    if str(error) != 'database is locked':
        raise
    print('LOCKED')
else:
    print('EXCLUSIVE')
finally:
    connection.close()
'''
    path = tmp_path / 'mailbox.sqlite3'
    mailbox = TaskMailbox(path)
    try:
        for reopen in (False, True):
            if reopen:
                other = TaskMailbox(path)
                other.close()
            result = subprocess.run([sys.executable, '-c', probe, str(path)],
                                    check=True, capture_output=True, text=True)
            assert result.stdout.strip() == 'LOCKED'
    finally:
        mailbox.close()
