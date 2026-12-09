from contextlib import closing
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from factorlab.integrations import disaster_recovery as dr
from factorlab.integrations.binance_futures_trading import demo_cloud_storage as storage
from factorlab.integrations.binance_futures_trading.demo_cloud_backup import SystemdRunner
from factorlab.integrations.binance_futures_trading.protocol import SafetyBlocked


REVISION = 'a' * 40


def ledger(path, mode='WAL'):
    with closing(sqlite3.connect(path)) as db, db:
        os.chmod(path, 0o600)
        db.execute(f'PRAGMA journal_mode={mode}')
        db.execute('CREATE TABLE events(id PRIMARY KEY, cash, order_id, checkpoint)')
        db.execute("INSERT INTO events VALUES (1, '100', 'original-order', 'original-state')")


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, 'machine_id', lambda: '1' * 32)
    root = tmp_path / 'state'
    root.mkdir(mode=0o700)
    ledger(root / 'account.sqlite3')
    ledger(root / 'deployments.sqlite3')
    ledger(root / 'runtime.sqlite3', 'DELETE')
    storage.atomic_json(root / 'binding.json', {'identity': 'original'})
    return root


def change(root):
    for path in root.glob('*.sqlite3'):
        with closing(sqlite3.connect(path, timeout=0)) as db, db:
            db.execute("UPDATE events SET cash='25', checkpoint='new-state'")
            db.execute("INSERT INTO events VALUES (2, '75', 'new-order', 'new-state')")


@pytest.mark.parametrize('compressed', [False, True])
def test_fixed_cut_survives_concurrent_writes_and_restore(state, tmp_path, compressed):
    with storage.periodic_recovery_snapshot(state, tmp_path / 'backup', 'binance', REVISION,
                                           compressed=compressed) as complete:
        change(state)
        storage.atomic_json(state / 'binding.json', {'identity': 'replacement'})
        backup = complete()
    manifest = storage.verify_snapshot(backup)
    restored = storage.restore_verified_state(backup, tmp_path / 'restored', manifest)
    for path in restored.glob('*.sqlite3'):
        with closing(sqlite3.connect(path)) as db:
            assert db.execute('SELECT * FROM events').fetchall() == [
                (1, '100', 'original-order', 'original-state')]
    assert storage._binding(restored / 'binding.json') == {'identity': 'original'}
    assert (restored / storage._QUARANTINE).exists()
    assert manifest['final_target'] is None


def test_external_mailbox_is_pinned_with_economic_ledgers(state, tmp_path):
    mailbox = tmp_path / 'tasks.sqlite3'
    ledger(mailbox)
    with storage.periodic_recovery_snapshot(state, tmp_path / 'backup', 'binance', REVISION,
                                           task_mailbox=mailbox) as complete:
        with closing(sqlite3.connect(mailbox)) as db, db:
            db.execute("UPDATE events SET checkpoint='acknowledged'")
        complete()
    storage.verify_snapshot(tmp_path / 'backup')
    with closing(sqlite3.connect(tmp_path / 'backup' / storage._TASK_MAILBOX)) as db:
        assert db.execute('SELECT checkpoint FROM events').fetchone() == ('original-state',)


def test_copy_failure_unpins_readers_and_never_publishes(state, tmp_path, monkeypatch):
    with storage.periodic_recovery_snapshot(state, tmp_path / 'backup', 'binance', REVISION) as complete:
        monkeypatch.setattr(storage, '_integrity', lambda *_: (_ for _ in ()).throw(ValueError('bad copy')))
        with pytest.raises(ValueError, match='bad copy'):
            complete()
    assert not (tmp_path / 'backup').exists()
    assert not list(tmp_path.glob('.backup-*'))
    change(state)
    with closing(sqlite3.connect(state / 'account.sqlite3')) as db:
        assert db.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()[0] == 0


def test_sealed_source_cannot_become_a_periodic_snapshot(state, tmp_path):
    storage.atomic_json(state / storage._QUARANTINE, {'reason': 'sealed'})
    with pytest.raises(SafetyBlocked, match='unsealed'):
        with storage.periodic_recovery_snapshot(state, tmp_path / 'backup', 'binance', REVISION):
            pytest.fail('sealed source was captured')


def mock_readiness_transport(monkeypatch):
    """Exercise coordinator ordering where inherited Unix FDs are unavailable."""
    import socket
    calls = []

    class Channel:
        def __init__(self, name, fd):
            self.name, self.fd = name, fd

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

        def fileno(self):
            return self.fd

        def close(self):
            calls.append(self.name + ':close')

        def settimeout(self, timeout):
            assert 0 < timeout <= 20

        def recv(self, size):
            assert size == 1
            calls.append('ready')
            return b'R'

        def sendall(self, value):
            assert value == b'C'
            calls.append('continue')

    class Process:
        returncode = 0

        def __init__(self, cmd, **kwargs):
            assert kwargs['pass_fds'] == (42,)
            assert kwargs['env']['FACTORLAB_SNAPSHOT_READY_FD'] == '42'
            assert kwargs['stdout'] is subprocess.PIPE
            assert kwargs['stderr'] is subprocess.PIPE
            calls.append('spawn')

        def __enter__(self):
            return self

        def __exit__(self, *args):
            calls.append('reaped')

        def communicate(self, *, timeout=None):
            calls.append('communicate')
            return '{}', ''

        def kill(self):
            calls.append('kill')

    monkeypatch.setattr(socket, 'socketpair', lambda: (Channel('parent', 41), Channel('child', 42)))
    monkeypatch.setattr(subprocess, 'Popen', Process)
    return calls


def test_real_worker_resumes_writers_before_online_copy(state, tmp_path, monkeypatch):
    if sys.platform != 'linux':
        calls = mock_readiness_transport(monkeypatch)
        result = SystemdRunner().run_python_module(dr.MODULE, ['snapshot'],
            on_snapshot_ready=lambda: calls.append('resume'), timeout=20)
        result.check_returncode()
        assert calls == ['spawn', 'child:close', 'ready', 'resume', 'continue',
                         'communicate', 'reaped', 'child:close', 'parent:close']
        return
    destination = tmp_path / 'backup'
    resumed = []

    def resume():
        resumed.append(True)
        change(state)

    result = SystemdRunner().run_python_module(dr.MODULE, [
        'snapshot', '--periodic', '--market', 'alpaca', '--state-root', str(state),
        '--destination', str(destination), '--revision', REVISION,
    ], on_snapshot_ready=resume, timeout=20)
    result.check_returncode()
    assert resumed == [True]
    manifest = storage.verify_snapshot(destination)
    assert (destination / storage._COMPRESSION_MANIFEST).is_file()
    restored = storage.restore_verified_state(destination, tmp_path / 'restored', manifest)
    with closing(sqlite3.connect(restored / 'account.sqlite3')) as db:
        assert db.execute('SELECT count(*) FROM events').fetchone() == (1,)


def test_coordinator_failure_terminates_worker_and_releases_cut(state, tmp_path, monkeypatch):
    if sys.platform != 'linux':
        calls = mock_readiness_transport(monkeypatch)
        def failed_resume():
            calls.append('resume')
            raise RuntimeError('restart failed')
        with pytest.raises(RuntimeError, match='restart failed'):
            SystemdRunner().run_python_module(dr.MODULE, ['snapshot'],
                on_snapshot_ready=failed_resume, timeout=20)
        assert calls == ['spawn', 'child:close', 'ready', 'resume', 'kill',
                         'communicate', 'reaped', 'child:close', 'parent:close']
        return
    def resume():
        raise RuntimeError('restart failed')

    with pytest.raises(RuntimeError, match='restart failed'):
        SystemdRunner().run_python_module(dr.MODULE, [
            'snapshot', '--periodic', '--market', 'alpaca', '--state-root', str(state),
            '--destination', str(tmp_path / 'backup'), '--revision', REVISION,
        ], on_snapshot_ready=resume, timeout=20)
    assert not (tmp_path / 'backup').exists()
    assert (tmp_path / '.backup.partial').is_dir()
    assert dr.main(['cleanup-periodic', '--state-root', str(state),
                    '--destination', str(tmp_path / 'backup')]) == 0
    assert not (tmp_path / '.backup.partial').exists()
    change(state)


def test_scheduled_backup_cli_preserves_bounded_child_error(tmp_path, monkeypatch, capsys):
    def failed(*args, **kwargs):
        raise subprocess.CalledProcessError(1, ['snapshot'], output='private snapshot content',
                                            stderr='x' * 9000 + 'PermissionError: snapshot denied')
    monkeypatch.setattr(dr, 'scheduled_alpaca_backup', failed)
    with pytest.raises(SystemExit) as error:
        dr.main(['schedule-alpaca', '--state-root', str(tmp_path),
                 '--backup-root', str(tmp_path / 'backups'), '--release', str(tmp_path),
                 '--recovery-file', str(tmp_path / 'resume.json')])
    assert error.value.code == 1
    output = capsys.readouterr()
    assert output.out == ''
    assert 'PermissionError: snapshot denied' in output.err
    assert 'private snapshot content' not in output.err
    assert len(output.err) < 8300


@pytest.mark.parametrize('describe_timeout', [False, True])
@pytest.mark.parametrize('snapshot_timeout', [300, 900])
@pytest.mark.parametrize('release_name, revision', [(REVISION, None), ('financing-release', REVISION)])
def test_scheduled_backup_records_only_stop_to_resume_window(state, tmp_path, release_name, revision,
                                                            snapshot_timeout, describe_timeout):
    release = tmp_path / release_name
    release.mkdir()
    backups = tmp_path / 'backups'
    backups.mkdir(mode=0o700)
    calls = []

    class Runner:
        def is_unit_active(self, unit):
            return True

        def stop_unit(self, unit):
            calls.append('stop')

        def start_unit(self, unit):
            calls.append('start')

        def run_python_module(self, module, args, *, on_snapshot_ready=None, timeout=300):
            if args[0] == 'cleanup-periodic':
                assert dr.main(args) == 0
                return subprocess.CompletedProcess(args, 0, '{}', '')
            if args[0] == 'describe':
                assert timeout == snapshot_timeout
                storage.verify_snapshot(Path(args[-1]))
                if describe_timeout:
                    raise subprocess.TimeoutExpired(args, timeout)
                return subprocess.CompletedProcess(args, 0, '{}', '')
            assert calls == ['stop']
            assert timeout == snapshot_timeout
            assert args[args.index('--revision') + 1] == REVISION
            destination = Path(args[args.index('--destination') + 1])
            with storage.periodic_recovery_snapshot(state, destination, 'binance', REVISION) as complete:
                on_snapshot_ready()
                assert calls == ['stop', 'start']
                change(state)
                complete()
            return subprocess.CompletedProcess(args, 0, '{}', '')

    def schedule():
        return dr.scheduled_alpaca_backup(state, backups, release, tmp_path / 'resume.json', 2, Runner(),
                                         revision=revision, snapshot_timeout=snapshot_timeout)

    if describe_timeout:
        with pytest.raises(subprocess.TimeoutExpired):
            schedule()
        retained, = backups.iterdir()
        storage.verify_snapshot(retained)
    else:
        result = schedule()
        assert result['verified']
        assert result['maintenance_downtime_seconds'] >= 0
    assert calls == ['stop', 'start']
    assert not (tmp_path / 'resume.json').exists()


def test_invalid_backup_revision_refuses_before_interrupting_owner(state, tmp_path):
    release = tmp_path / 'financing-release'
    release.mkdir()
    recovery_file = tmp_path / 'resume.json'

    class Runner:
        def is_unit_active(self, unit):
            pytest.fail('invalid revision reached service coordination')

    with pytest.raises(SafetyBlocked, match='full commit ID'):
        dr.scheduled_alpaca_backup(state, tmp_path / 'backups', release, recovery_file, 2, Runner())
    assert not recovery_file.exists()


@pytest.mark.parametrize('snapshot_timeout', [0, -1])
def test_invalid_snapshot_timeout_refuses_before_interrupting_owner(state, tmp_path, snapshot_timeout):
    release = tmp_path / REVISION
    release.mkdir()

    class Runner:
        def is_unit_active(self, unit):
            pytest.fail('invalid timeout reached service coordination')

    with pytest.raises(ValueError, match='timeout must be positive'):
        dr.scheduled_alpaca_backup(state, tmp_path / 'backups', release, tmp_path / 'resume.json', 2,
                                   Runner(), snapshot_timeout=snapshot_timeout)


@pytest.mark.parametrize('restart', [False, True])
def test_recovery_cleans_only_recorded_attempt(state, tmp_path, restart):
    destination = tmp_path / 'backup'
    staging = tmp_path / '.backup.partial'
    staging.mkdir(mode=0o700)
    (staging / 'partial.sqlite3').write_bytes(b'incomplete')
    unrelated = tmp_path / '.another.partial'
    unrelated.mkdir(mode=0o700)
    marker = tmp_path / 'resume.json'
    storage.atomic_json(marker, {'restart': restart, 'destination': str(destination)})
    starts = []

    class Runner:
        def start_unit(self, unit):
            starts.append(unit)

        def run_python_module(self, module, args, *, timeout):
            assert timeout == 300
            assert dr.main(args) == 0
            return subprocess.CompletedProcess(args, 0, '{}', '')

    dr.finish_alpaca_backup(marker, state, Runner())
    assert starts == ([dr.ALPACA_UNIT] if restart else [])
    assert not staging.exists()
    assert unrelated.is_dir()
    assert not marker.exists()
