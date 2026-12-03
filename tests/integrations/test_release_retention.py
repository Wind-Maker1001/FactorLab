from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from tools.release_retention import deployment_references, prune_releases, referenced_paths, release_plan


def release(root, name):
    path = root / name
    path.mkdir(parents=True)
    (path / 'source.py').write_text(name)
    return path


def test_cross_release_interpreter_rollback_and_recovery_closure(tmp_path):
    root = tmp_path / 'releases'
    current = release(root, 'current-source')
    interpreter = release(root, 'older-interpreter')
    recovery = release(root, 'recovery-source')
    rollback = release(root, 'rollback-source')
    unused = release(root, 'orphan')
    bin_dir = current / 'venv' / 'bin'
    bin_dir.mkdir(parents=True)
    (bin_dir / 'python').symlink_to(interpreter / 'source.py')
    paths = {current / 'src': 'running source', recovery / 'src': 'prepared recovery',
             rollback: 'previous release'}
    plan = release_plan([root], paths)
    assert {Path(item['path']) for item in plan['keep']} == {current, interpreter, recovery, rollback}
    assert plan['remove'] == [str(unused)]
    receipt = prune_releases([root], [unused], references=lambda: paths)
    assert receipt['removed'] == [str(unused)]
    assert {item.name for item in root.iterdir()} == {current.name, interpreter.name, recovery.name, rollback.name}
    for path in (current, interpreter, recovery, rollback):
        assert (path / 'source.py').read_text() == path.name
    assert receipt['filesystems'][0]['available_before'] >= 0
    assert receipt['filesystems'][0]['available_after'] >= 0


def test_current_reference_preserves_intermediate_release_in_symlink_chain(tmp_path):
    root = tmp_path / 'releases'
    source = release(root, 'source')
    interpreter = release(root, 'python')
    (source / 'python').symlink_to(interpreter / 'source.py')
    current = tmp_path / 'current-python'
    current.symlink_to(source / 'python')
    plan = release_plan([root], {current: 'effective executable'})
    assert {Path(item['path']) for item in plan['keep']} == {source, interpreter}
    assert plan['remove'] == []


def test_venv_configuration_and_pth_retain_transitive_dependencies(tmp_path):
    root = tmp_path / 'releases'
    current = release(root, 'current')
    python = release(root, 'python')
    imports = release(root, 'imports')
    (current / 'pyvenv.cfg').write_text(f'home = {python.as_posix()}/bin\n')
    (python / 'shared.pth').write_text(f'{imports.as_posix()}/src\n')
    assert release_plan([root], {current: 'current'})['remove'] == []


def test_newly_acquired_reference_refuses_entire_deletion_set(tmp_path):
    root = tmp_path / 'releases'
    current = release(root, 'current')
    candidate = release(root, 'candidate')
    orphan = release(root, 'orphan')
    assert set(release_plan([root], {current: 'current'})['remove']) == {str(candidate), str(orphan)}
    with pytest.raises(ValueError, match='referenced'):
        prune_releases([root], [orphan, candidate], references=lambda: {
            current: 'current', candidate: 'newly requested migration'})
    assert (orphan / 'source.py').read_text() == 'orphan'
    assert (candidate / 'source.py').read_text() == 'candidate'
    outside = release(tmp_path / 'other', 'ledger')
    with pytest.raises(ValueError, match='outside'):
        prune_releases([root], [outside], references=lambda: {current: 'current'})
    assert (outside / 'source.py').read_text() == 'ledger'


def test_pruning_does_not_follow_symlinks_inside_orphans(tmp_path):
    root = tmp_path / 'releases'
    current = release(root, 'current')
    orphan = release(root, 'orphan')
    ledger = tmp_path / 'official-state'
    ledger.mkdir()
    (ledger / 'orders').write_text('official orders')
    (orphan / 'state').symlink_to(ledger, target_is_directory=True)
    prune_releases([root], [orphan], references=lambda: {current: 'current'})
    assert (ledger / 'orders').read_text() == 'official orders'
    assert (current / 'source.py').read_text() == 'current'


def test_unmapped_runtime_rejects_collection_before_system_scan(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, 'factorlab.strategies.runtime_migration', SimpleNamespace(
        runtime_references=lambda root, *, market: {
            'paths': [], 'unresolved_runtime_sha256': ['legacy-runtime']}))
    with pytest.raises(ValueError, match='legacy-runtime'):
        deployment_references([], states=[('binance', tmp_path)])


def test_effective_backup_service_and_persisted_runtime_protect_old_releases(tmp_path, monkeypatch):
    root = tmp_path / 'releases'
    current = release(root, 'current-source')
    interpreter = release(root, 'old-python')
    backup = release(root, 'old-backup-source')
    prepared = release(root, 'prepared-runtime')
    orphan = release(root, 'orphan')
    (tmp_path / 'current').symlink_to(current, target_is_directory=True)
    proc = tmp_path / 'proc'
    proc.mkdir()
    monkeypatch.setitem(sys.modules, 'factorlab.strategies.runtime_migration', SimpleNamespace(
        runtime_references=lambda state, *, market: {
            'paths': [str(prepared)], 'unresolved_runtime_sha256': []}))

    def systemctl(command, *, text):
        assert text
        if command[1] == 'list-unit-files':
            return 'factorlab-backup.service static -\nfactorlab-worker@.service disabled -\n'
        if command[1] == 'list-units':
            return 'factorlab-backup.service loaded inactive dead\n'
        assert command[1:3] == ['show', 'factorlab-backup.service']
        return (f'ExecStart={{ path={interpreter.as_posix()}/bin/python ; }}\n'
                f'Environment=PYTHONPATH={backup.as_posix()}/src\n')

    monkeypatch.setattr('tools.release_retention.subprocess.check_output', systemctl)
    references = deployment_references([root], states=[('binance', tmp_path / 'state')], proc=proc)
    plan = release_plan([root], references)
    assert {Path(item['path']) for item in plan['keep']} == {current, interpreter, backup, prepared}
    assert plan['remove'] == [str(orphan)]


def test_process_source_environment_and_open_files_are_release_references(tmp_path, monkeypatch):
    root = tmp_path / 'releases'
    python = release(root, 'python')
    source = release(root, 'source')
    mapped = release(root, 'mapped')
    opened = release(root, 'opened')
    proc = tmp_path / 'proc'
    process = proc / '123'
    (process / 'fd').mkdir(parents=True)
    (process / 'exe').symlink_to(python / 'source.py')
    (process / 'cwd').symlink_to(tmp_path, target_is_directory=True)
    (process / 'cmdline').write_bytes(b'python\x00-m\x00factorlab\x00')
    (process / 'environ').write_bytes(f'PYTHONPATH={source.as_posix()}/src\x00'.encode())
    (process / 'maps').write_text(f'0000-1000 r--p 0 00:00 1 {mapped.as_posix()}/source.py\n')
    (process / 'fd' / '7').symlink_to(opened / 'source.py')
    monkeypatch.setitem(sys.modules, 'factorlab.strategies.runtime_migration', SimpleNamespace(
        runtime_references=lambda state, *, market: {
            'paths': [], 'unresolved_runtime_sha256': []}))
    monkeypatch.setattr('tools.release_retention.subprocess.check_output', lambda *_, **__: '')
    references = deployment_references([root], states=[], proc=proc)
    plan = release_plan([root], references)
    assert {Path(item['path']) for item in plan['keep']} == {python, source, mapped, opened}
    assert plan['remove'] == []


def test_configuration_paths_are_extracted_without_environment_values():
    paths = referenced_paths('PYTHONPATH=/opt/releases/source/src\x00TOKEN=not-a-path\n'
                             'ExecStart={ path=/opt/releases/python/bin/python ; argv[]=--run; }')
    assert paths == [Path('/opt/releases/source/src'), Path('/opt/releases/python/bin/python')]
