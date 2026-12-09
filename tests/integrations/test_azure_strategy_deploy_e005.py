"""Cold timer dispatch and persisted restart contracts."""
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from factorlab.integrations.binance_futures_trading import azure_strategy_deploy as deploy


def test_empty_without_database_does_not_spawn_or_create(tmp_path, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail('empty inbox spawned a process')
    monkeypatch.setattr(deploy.subprocess, 'run', unexpected)
    assert deploy.drive(tmp_path, tmp_path, 'hot') == {'event': 'STRATEGY_INBOX_CYCLE'}
    assert not (tmp_path / 'strategy-deployment.sqlite3').exists()
    assert deploy.cycle(tmp_path, tmp_path) == []


def ready_database(root):
    path = root / 'strategy-deployment.sqlite3'
    with closing(sqlite3.connect(path)) as db:
        db.execute('CREATE TABLE switches (phase TEXT, boot TEXT)')
        db.execute("INSERT INTO switches VALUES ('READY_RESTART', '123')")
        db.commit()
    return path


@pytest.mark.parametrize('pid,restarts', [('123', True), ('456', False), ('0', False)])
def test_empty_inbox_preserves_ready_restart(tmp_path, monkeypatch, pid, restarts):
    path = ready_database(tmp_path)
    calls = []
    monkeypatch.setattr(deploy.subprocess, 'check_output', lambda *a, **k: pid + '\n')
    monkeypatch.setattr(deploy.subprocess, 'run', lambda command, **k: calls.append(command))
    result = deploy.drive(tmp_path, tmp_path, 'restart')
    assert calls == ([['systemctl', 'restart', 'factorlab-demo-execute.service']] if restarts else [])
    assert result['event'] == ('STRATEGY_CONTROLLED_RESTART' if restarts else 'STRATEGY_INBOX_CYCLE')
    with closing(sqlite3.connect(path)) as db:
        assert db.execute('SELECT phase, boot FROM switches').fetchone() == ('READY_RESTART', '123')


def test_interrupted_restart_is_retried_from_persisted_state(tmp_path, monkeypatch):
    ready_database(tmp_path)
    monkeypatch.setattr(deploy.subprocess, 'check_output', lambda *a, **k: '123')
    calls = []
    def restart(command, **kwargs):
        calls.append(command)
        if len(calls) == 1:
            raise subprocess.CalledProcessError(1, command)
    monkeypatch.setattr(deploy.subprocess, 'run', restart)
    with pytest.raises(subprocess.CalledProcessError):
        deploy.drive(tmp_path, tmp_path, 'restart')
    assert deploy.drive(tmp_path, tmp_path, 'restart')['old_pid'] == '123'
    assert len(calls) == 2


def test_candidate_cycle_delegates_before_readonly_restart_scan(tmp_path, monkeypatch):
    (tmp_path / 'queued.candidate.json').write_text('{}')
    calls = []
    def owner_cycle(command, **kwargs):
        calls.append(command)
        ready_database(tmp_path)
    monkeypatch.setattr(deploy.subprocess, 'run', owner_cycle)
    monkeypatch.setattr(deploy.subprocess, 'check_output', lambda *a, **k: '456')
    deploy.drive(tmp_path, tmp_path, 'restart')
    assert len(calls) == 1
    assert calls[0][:4] == ['runuser', '-u', 'factorlab-demo', '--']
    assert calls[0][-2:] == ['--mode', 'restart']


def test_cold_empty_cli_does_not_import_deployment_stack(tmp_path):
    script = '''
import sys
from pathlib import Path
from factorlab.integrations.binance_futures_trading.azure_strategy_deploy import main
main(['drive', '--state-root', sys.argv[1], '--inbox', sys.argv[1]])
assert not any(name in sys.modules for name in (
    'sqlite3',
    'factorlab.integrations.binance_futures_trading.strategy_deployment',
    'factorlab.integrations.binance_futures_trading.strategy_package',
    'factorlab.integrations.binance_futures_trading.champion_release_adapter',
))
'''
    env = os.environ.copy()
    env['PYTHONPATH'] = str(Path(deploy.__file__).parents[3])
    subprocess.run([sys.executable, '-c', script, str(tmp_path)], env=env, check=True,
                   capture_output=True, text=True)
