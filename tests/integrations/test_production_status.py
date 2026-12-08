from copy import deepcopy
import json
from pathlib import Path

from factorlab.integrations import production_status as status


def transition():
    before = dict(boot_id='boot', invocation_id='old',
                  process=dict(pid=12, start_ticks=100, revision='a'))
    after = dict(boot_id='boot', invocation_id='new',
                 process=dict(pid=13, start_ticks=200, revision='b'))
    receipt = dict(event='RUNTIME_DEPLOYED', commit='b', boot_id='boot', old_pid=12,
                   pid=13, old_start_ticks=100, start_ticks=200,
                   old_invocation_id='old', invocation_id='new')
    return before, after, receipt


def test_transition_requires_both_exact_process_identities():
    before, after, receipt = transition()
    assert status.deployment_transition(before, after, receipt) == 'PLANNED_DEPLOYMENT'
    for key in receipt:
        changed = dict(receipt)
        changed.pop(key)
        assert status.deployment_transition(before, after, changed) == 'UNATTRIBUTED_PROCESS_CHANGE'
    assert status.deployment_transition(before, after, None) == 'UNATTRIBUTED_PROCESS_CHANGE'


def test_pid_reuse_and_boot_change_are_not_planned_deployment():
    before, after, receipt = transition()
    after['process']['pid'] = before['process']['pid']
    assert status.deployment_transition(before, after, receipt) == 'UNATTRIBUTED_PROCESS_CHANGE'
    assert status.deployment_transition(before, deepcopy(before), None) == 'UNCHANGED'
    after['boot_id'] = 'another-boot'
    assert status.deployment_transition(before, after, receipt) == 'HOST_RESTART'


def test_inventory_projects_only_permitted_environment(monkeypatch):
    monkeypatch.setattr(status.subprocess, 'check_output', lambda *a, **kw:
                        'Id=test.service\nMainPID=12\nExecStart={ argv[]=/python --token private; }\n'
                        'Environment=TOKEN=private PYTHONPATH=/source FACTORLAB_ALPACA_STATE_ROOT=/state\n')
    result = status.unit_properties('test.service')
    assert result['environment'] == {'PYTHONPATH': '/source', 'FACTORLAB_ALPACA_STATE_ROOT': '/state'}
    assert 'private' not in json.dumps(result)


def test_release_presence_does_not_certify_rollback(tmp_path):
    releases = tmp_path / 'releases'
    release = releases / 'b'
    release.mkdir(parents=True)
    (release / 'revision').write_text('b\n')
    (release / 'dependencies.txt').write_text('numpy==2.3.5\nscipy==1.17.1\n')
    (tmp_path / 'previous-release').write_text('/release/a\n')
    (tmp_path / 'current').symlink_to(release, target_is_directory=True)
    inventory = status.release_inventory(tmp_path)
    assert inventory['revision'] == 'b'
    assert inventory['dependencies'] == ['numpy==2.3.5', 'scipy==1.17.1']
    assert inventory['previous'] == '/release/a'
    assert inventory['rollback_status'] == 'REQUIRES_RUNTIME_AND_STATE_ADMISSION'
    assert inventory['deployment_receipt'] is None


def test_process_identity_handles_spaces_in_comm_and_redacts_argv(tmp_path):
    proc = tmp_path / '12'
    proc.mkdir()
    executable = tmp_path / 'python'
    executable.touch()
    (proc / 'exe').symlink_to(executable)
    (proc / 'cmdline').write_bytes(b'/release/python\0-m\0runtime\0--revision\0b\0--secret\0private\0')
    (proc / 'environ').write_bytes(b'TOKEN=private\0PYTHONPATH=/source\0')
    (proc / 'stat').write_text('12 (worker (with spaces)) S ' + ' '.join(['0'] * 18 + ['250']))
    identity = status.process_identity(12, tmp_path)
    assert identity['start_ticks'] == 250
    assert identity['revision'] == 'b'
    assert identity['pythonpath'] == '/source'
    assert 'private' not in json.dumps(identity)

    commit = 'a' * 40
    interpreter = tmp_path / 'releases' / commit / 'venv' / 'bin' / 'python'
    (proc / 'cmdline').write_bytes((str(interpreter) + '\0-I\0-m\0runtime\0').encode())
    installed = status.process_identity(12, tmp_path)
    assert installed['revision'] == commit
    before, after, receipt = transition()
    after['process'].update(installed)
    receipt.update(pid=installed['pid'], start_ticks=installed['start_ticks'], commit=commit)
    assert status.deployment_transition(before, after, receipt) == 'PLANNED_DEPLOYMENT'
    (proc / 'cmdline').write_bytes((str(interpreter) + '\0-m\0runtime\0').encode())
    assert status.process_identity(12, tmp_path)['revision'] is None
