"""Check the backup recovery unit and exercise it under an opt-in systemd manager."""

import argparse
from configparser import ConfigParser
import json
import os
from pathlib import Path
import shlex
import signal
import subprocess
import sys
from time import time
from uuid import uuid4

import pytest

from factorlab.integrations.binance_futures_trading import demo_cloud_backup as backup
from factorlab.integrations.binance_futures_trading.demo_cloud_monitor import run_monitor_cycle


def test_backup_unit_preserves_recovery_after_cgroup_termination():
    unit_path = Path(__file__).resolve().parents[2] / 'deploy' / 'systemd' / 'factorlab-demo-backup.service'
    unit = ConfigParser(interpolation=None, strict=False)
    unit.read(unit_path, encoding='utf-8')
    service = unit['Service']

    start = shlex.split(service['ExecStart'])
    recover = shlex.split(service['ExecStopPost'])
    assert start[1:4] == ['-m', backup.__name__, 'run-scheduled']
    assert recover[1:4] == ['-m', backup.__name__, 'recover-scheduled']
    for command in (start, recover):
        checkpoint_path = command[command.index('--recovery-directory') + 1]
        assert checkpoint_path == '${RUNTIME_DIRECTORY}'

    assert service['Type'] == 'oneshot'
    assert service['RuntimeDirectory'] == 'factorlab-demo-backup'
    assert service['RuntimeDirectoryMode'] == '0700'
    assert service['TimeoutStartSec'] == '45min'
    assert service['TimeoutStartFailureMode'] == 'abort'
    assert service['WatchdogSignal'] == 'SIGTERM'
    assert service['TimeoutAbortSec'] == '15s'
    assert service['KillMode'] == 'control-group'
    assert service['TimeoutStopSec'] == '13min'


def test_readiness_and_completion_share_deadline(monkeypatch):
    import socket

    clock = [0.0]
    observed = []

    class Channel:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def fileno(self):
            return 3

        def close(self):
            pass

        def settimeout(self, seconds):
            observed.append(seconds)

        def recv(self, _):
            clock[0] = 7.0
            return b'R'

        def sendall(self, _):
            pass

    class Process(Channel):
        def communicate(self, *, timeout=None):
            observed.append(timeout)
            if timeout is not None:
                raise subprocess.TimeoutExpired('worker', timeout)
            return '', ''

        def kill(self):
            observed.append('killed')

    monkeypatch.setattr(socket, 'socketpair', lambda: (Channel(), Channel()))
    monkeypatch.setattr(backup.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(subprocess, 'Popen', lambda *_, **__: Process())

    def resume():
        clock[0] += 2.0

    with pytest.raises(subprocess.TimeoutExpired):
        backup.SystemdRunner().run_python_module('unused', [], timeout=10, on_snapshot_ready=resume)
    assert observed == [10.0, 1.0, 1.0, 'killed', None]


@pytest.mark.skipif(sys.platform != 'linux', reason='POSIX inherited readiness socket')
def test_real_readiness_worker_deadline_reaps_child(tmp_path, monkeypatch):
    import time as clock
    module = tmp_path / 'r10_deadline_worker.py'
    marker = tmp_path / 'worker.pid'
    module.write_text('import os, signal, socket, sys\n'
                      'from pathlib import Path\n'
                      'Path(sys.argv[1]).write_text(str(os.getpid()))\n'
                      'channel = socket.socket(fileno=int(os.environ["FACTORLAB_SNAPSHOT_READY_FD"]))\n'
                      'channel.sendall(b"R")\n'
                      'channel.recv(1)\n'
                      'signal.pause()\n')
    monkeypatch.setenv('PYTHONPATH', str(tmp_path))
    started = clock.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        backup.SystemdRunner().run_python_module('r10_deadline_worker', [str(marker)],
                                                timeout=0.5, on_snapshot_ready=lambda: None)
    elapsed = clock.monotonic() - started
    assert 0.45 <= elapsed < 1.5
    with pytest.raises(ProcessLookupError):
        os.kill(int(marker.read_text()), 0)
    print(f'readiness_deadline_seconds={elapsed:.6f} budget_seconds=0.5')


@pytest.mark.parametrize('mailbox', [False, True])
@pytest.mark.parametrize('directive', ['ExecStart', 'ExecStopPost'])
def test_effective_backup_commands_parse_before_execution(monkeypatch, mailbox, directive):
    systemd = Path(__file__).resolve().parents[2] / 'deploy' / 'systemd'
    unit = ConfigParser(interpolation=None, strict=False)
    unit.read(systemd / 'factorlab-demo-backup.service', encoding='utf-8')
    if mailbox:
        unit.read(systemd / 'factorlab-demo-backup-task-mailbox.conf', encoding='utf-8')
    command = shlex.split(unit['Service'][directive])
    values = {
        'FACTORLAB_DEMO_STATE_ROOT': '/synthetic/state',
        'FACTORLAB_DEMO_BACKUP_ROOT': '/synthetic/backups',
        'FACTORLAB_DEMO_BACKUP_RETENTION_DAYS': '14',
        'FACTORLAB_DEMO_BACKUP_MIN_VALID_COPIES': '1',
        'RUNTIME_DIRECTORY': '/synthetic/runtime',
    }
    arguments = [values.get(token[2:-1], token) if token.startswith('${') else token
                 for token in command[3:]]
    parsed = []
    real_parse_args = argparse.ArgumentParser.parse_args

    class ParsedBeforeExecution(Exception):
        pass

    def capture(parser, args=None, namespace=None):
        parsed.append(real_parse_args(parser, args, namespace))
        raise ParsedBeforeExecution

    monkeypatch.setattr(argparse.ArgumentParser, 'parse_args', capture)
    with pytest.raises(ParsedBeforeExecution):
        backup.main(arguments)
    args, = parsed
    assert args.action == ('run-scheduled' if directive == 'ExecStart' else 'recover-scheduled')
    assert args.state_root == Path('/synthetic/state')
    assert args.backup_root == Path('/synthetic/backups')
    assert args.recovery_directory == Path('/synthetic/runtime')
    if directive == 'ExecStart':
        assert args.retention_days == 14
        assert args.min_valid_copies == 1
        assert args.drill_restore is mailbox
        assert args.task_mailbox == (
            Path('/var/lib/factorlab-tradfi-observer/task-mailbox/tasks.sqlite3') if mailbox else None
        )
        assert args.observer_root == (Path('/var/lib/factorlab-tradfi-observer') if mailbox else None)


def _systemctl(*arguments):
    return subprocess.check_output(['systemctl', *arguments], text=True, timeout=30).strip()


def _main_pid(unit):
    return int(_systemctl('show', '-p', 'MainPID', '--value', unit))


_HANGING_CHILD = '''
import fcntl
import signal
import sys

signal.signal(signal.SIGTERM, signal.SIG_IGN if sys.argv[2] == 'timeout' else signal.SIG_DFL)
with open(sys.argv[1], 'a') as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    print('locked', flush=True)
    signal.pause()
'''


class _FaultRunner(backup.SystemdRunner):
    def read_health(self, state_root, *, unit=None):
        pid = _main_pid(unit)
        assert pid > 0
        return {
            'mode': 'EXECUTE',
            'status': 'RUNNING',
            'desired': 'RUNNING',
            'pid': pid,
            'alive': True,
            'ready': True,
            'execute_healthy': True,
            'account_recovered': True,
            'market_fresh': True,
            'unknown_count': 0,
            'global_budget': {'consumed': {'posts': 7, 'submitted_notional': '41.3308000'}},
            'systemd': {'active_state': 'active', 'sub_state': 'running', 'main_pid': pid},
        }

    def run_python_module(self, module, args, **kwargs):
        if args[0] != 'backup':
            return super().run_python_module(module, args, **kwargs)

        mode = os.environ['C07_FAULT_TEST_MODE']
        fault_dir = Path(os.environ['C07_FAULT_TEST_DIR'])
        if mode == 'timeout':
            def record_sigterm(*_):
                (fault_dir / 'received-sigterm').touch()

            signal.signal(signal.SIGTERM, record_sigterm)
        else:
            signal.signal(signal.SIGTERM, signal.SIG_DFL)

        lock_path = fault_dir / 'backup.lock'
        with subprocess.Popen(
            [sys.executable, '-c', _HANGING_CHILD, str(lock_path), mode],
            stdout=subprocess.PIPE,
            text=True,
        ) as child:
            assert child.stdout.readline().strip() == 'locked'
            if mode == 'sigterm':
                os.kill(os.getpid(), signal.SIGTERM)
            child.wait()
        raise AssertionError('backup child exited before systemd terminated the service')


@pytest.fixture
def transient_units():
    suffix = uuid4().hex
    backup_unit = f'factorlab-c07-test-backup-{suffix}.service'
    owner_unit = f'factorlab-c07-test-owner-{suffix}.service'
    try:
        yield backup_unit, owner_unit
    finally:
        # Let ExecStopPost finish before tearing down the unit it can restore.
        for unit in (backup_unit, owner_unit):
            subprocess.run(['systemctl', 'stop', unit], check=False, capture_output=True, timeout=30)
        subprocess.run(['systemctl', 'reset-failed', backup_unit], check=False, capture_output=True, timeout=30)


def _exercise_systemd_termination(tmp_path, transient_units, mode, expected_result, expected_signal):
    import fcntl

    backup_unit, owner_unit = transient_units
    state_root = tmp_path / 'state'
    backup_root = tmp_path / 'backups'
    state_root.mkdir(mode=0o700)
    backup_root.mkdir(mode=0o700)
    subprocess.run([
        'systemd-run', f'--unit={owner_unit}', '--property=Type=exec', '--',
        sys.executable, '-c', 'import signal; signal.pause()',
    ], check=True, capture_output=True, text=True, timeout=30)
    runner = _FaultRunner(service_user='root')
    pre_health = runner.read_health(state_root, unit=owner_unit)
    original_pid = pre_health['pid']
    pre_health.update(systemd_unit=owner_unit, starts=1)
    monitor_dir = tmp_path / 'monitoring'
    run_monitor_cycle(pre_health, monitor_dir, now=time(), backup_root=backup_root)

    source_root = Path(__file__).resolve().parents[2] / 'src'
    python_path = os.pathsep.join(filter(None, (str(source_root), os.environ.get('PYTHONPATH'))))
    helper = [sys.executable, str(Path(__file__).resolve())]
    common = [
        '--state-root', str(state_root), '--backup-root', str(backup_root),
        '--service-user', 'root', '--reconcile-timeout', '5',
    ]
    post_stop = shlex.join([*helper, 'recover-scheduled', *common])
    result = subprocess.run([
        'systemd-run', '--wait', '--pipe', f'--unit={backup_unit}',
        '--property=Type=oneshot', '--property=KillMode=control-group',
        # Keep the stopped transient owner loaded until ExecStopPost can start it again.
        f'--property=Wants={owner_unit}',
        f'--property=RuntimeDirectory={backup_unit.removesuffix(".service")}',
        '--property=RuntimeDirectoryMode=0700',
        '--property=TimeoutStartSec=8s', '--property=TimeoutStartFailureMode=abort',
        '--property=WatchdogSignal=SIGTERM', '--property=TimeoutAbortSec=1s',
        '--property=TimeoutStopSec=20s', f'--property=ExecStopPost={post_stop}',
        f'--setenv=PYTHONPATH={python_path}', f'--setenv=C07_FAULT_TEST_MODE={mode}',
        f'--setenv=C07_FAULT_TEST_DIR={tmp_path}', '--',
        *helper, 'run-scheduled', *common, '--units', owner_unit, '--min-free-bytes', '0',
    ], capture_output=True, text=True, timeout=35)
    assert result.returncode != 0
    unit_result = _systemctl('show', '-p', 'Result', '-p', 'ExecMainStatus', backup_unit)
    assert f'Result={expected_result}' in unit_result.splitlines(), result.stderr
    assert f'ExecMainStatus={expected_signal.value}' in unit_result.splitlines(), result.stderr
    if mode == 'timeout':
        assert (tmp_path / 'received-sigterm').is_file()
    with (tmp_path / 'backup.lock').open('r') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

    status = json.loads((backup_root / backup.STATUS_FILENAME).read_text(encoding='utf-8'))
    assert status['status'] == 'FAILED'
    assert status['error_category']
    maintenance = status['maintenance_window']
    assert maintenance['interrupted_unit'] == owner_unit
    assert maintenance['restart_succeeded'] is True
    assert maintenance['reconcile_verified'] is True
    assert maintenance['pre_health']['pid'] == original_pid
    recovered_pid = _main_pid(owner_unit)
    assert recovered_pid != original_pid
    assert maintenance['post_health']['pid'] == recovered_pid
    assert maintenance['post_health']['unknown_count'] == 0
    assert maintenance['post_health']['consumed_posts'] == 7
    assert maintenance['post_health']['consumed_submitted_notional'] == '41.3308000'
    post_health = runner.read_health(state_root, unit=owner_unit)
    post_health.update(systemd_unit=owner_unit, starts=2)
    cycle = run_monitor_cycle(post_health, monitor_dir, now=time(), backup_root=backup_root)
    assert {'maintenance_failure', 'unexpected_restart'} <= set(cycle['active_alert_keys'])
    assert all(event['event'] != 'MAINTENANCE_RESTART' for event in cycle['events'])


if sys.platform == 'linux' and os.environ.get('FACTORLAB_TEST_SYSTEMD') == '1':
    @pytest.mark.parametrize(('mode', 'expected_result', 'expected_signal'), [
        ('sigterm', 'signal', signal.SIGTERM),
        ('timeout', 'timeout', signal.SIGKILL),
    ])
    def test_systemd_restores_original_unit_after_backup_process_is_killed(
        tmp_path, transient_units, mode, expected_result, expected_signal,
    ):
        _exercise_systemd_termination(tmp_path, transient_units, mode, expected_result, expected_signal)


if __name__ == '__main__':
    backup.SystemdRunner = _FaultRunner
    raise SystemExit(backup.main([
        *sys.argv[1:], '--recovery-directory', os.environ['RUNTIME_DIRECTORY'],
    ]))
