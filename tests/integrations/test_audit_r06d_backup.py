from contextlib import closing
from collections import Counter
import json
from types import SimpleNamespace

import pytest

from factorlab.integrations.binance_futures_trading import demo_cloud_backup as backup
from factorlab.integrations.binance_futures_trading import demo_cloud_storage as storage
from tests.integrations.test_demo_cloud_backup import _seed_execute_state


def snapshot(tmp_path):
    source = tmp_path / 'source'
    _seed_execute_state(source, include_secret_decoy=False)
    root = tmp_path / 'backups'
    root.mkdir(mode=0o700)
    return backup.create_backup(source, root, name='backup-20261209T010000Z')


def test_public_inspection_rejects_missing_manifest_before_opening_databases(tmp_path, monkeypatch):
    root = tmp_path / 'state'
    root.mkdir(mode=0o700)
    path = root / 'runtime.sqlite3'
    path.write_bytes(b'corrupt database')
    path.chmod(0o600)

    def unexpected_integrity(*args, **kwargs):
        raise AssertionError('manifest rejection must precede SQLite inspection')

    monkeypatch.setattr(storage, '_integrity', unexpected_integrity)
    with pytest.raises(backup.SafetyBlocked, match='backup manifest missing'):
        backup.inspect_state_snapshot(root, expect_backup_manifest=True)


def test_compressed_verify_and_drill_keep_independent_source_and_target_checks(tmp_path, monkeypatch):
    root = snapshot(tmp_path)
    calls = Counter()
    expansions = []
    integrity = storage._integrity
    temporary = storage.tempfile.TemporaryDirectory

    def checked(path, **kwargs):
        calls[path] += 1
        return integrity(path, **kwargs)

    def expanded(*args, **kwargs):
        expansions.append(kwargs['dir'])
        return temporary(*args, **kwargs)

    monkeypatch.setattr(storage, '_integrity', checked)
    monkeypatch.setattr(storage.tempfile, 'TemporaryDirectory', expanded)
    report = backup.verify_backup(root)
    assert len(expansions) == 1
    assert sum(calls.values()) == report['database_count']
    calls.clear()
    expansions.clear()
    result = backup.drill_restore(root, work_parent=tmp_path)
    assert result['passed']
    assert expansions == [tmp_path]
    assert sum(calls.values()) == 2 * report['database_count']
    assert set(calls.values()) == {1}
    assert not list(tmp_path.glob('.snapshot-expand-*'))
    assert not list(tmp_path.glob('.restore-drill-*'))
    assert backup.verify_backup(root)['valid']


@pytest.mark.parametrize('operation', [backup.verify_backup, backup.drill_restore])
def test_requested_workspace_is_budgeted_before_expansion(tmp_path, monkeypatch, operation):
    root = snapshot(tmp_path)
    parent = tmp_path / 'workspace'
    parent.mkdir(mode=0o700)
    encoded = json.loads((root / storage._COMPRESSION_MANIFEST).read_bytes())
    stored = {record['path'] for record in encoded['databases'].values()}
    expanded = sum(record['bytes'] for record in encoded['databases'].values()) + sum(
        (root / name).stat().st_size for name in encoded['files'] if name not in stored)
    required = expanded + storage.WORKSPACE_MARGIN
    usage_paths = []

    def usage(path):
        usage_paths.append(path)
        return SimpleNamespace(free=required - 1)

    def unexpected_temporary(*args, **kwargs):
        raise AssertionError('insufficient capacity must reject before temporary creation')

    monkeypatch.setattr(storage.shutil, 'disk_usage', usage)
    monkeypatch.setattr(storage.tempfile, 'TemporaryDirectory', unexpected_temporary)
    with pytest.raises(backup.SafetyBlocked, match=f'required_bytes={required}'):
        operation(root, work_parent=parent)
    assert usage_paths == [parent]
    assert list(parent.iterdir()) == []


def test_drill_rejects_corruption_at_restore_target(tmp_path, monkeypatch):
    root = snapshot(tmp_path)
    publish = storage._publish_expanded_restore

    def corrupt(expanded, destination):
        result = publish(expanded, destination)
        (destination / 'runtime.sqlite3').write_bytes(b'corrupt restored target')
        return result

    monkeypatch.setattr(storage, '_publish_expanded_restore', corrupt)
    with pytest.raises(storage.sqlite3.DatabaseError):
        backup.drill_restore(root)
    assert not list(root.parent.glob('.restore-drill-*'))
    assert backup.verify_backup(root)['valid']


def test_drill_rejects_change_after_source_report(tmp_path, monkeypatch):
    root = snapshot(tmp_path)
    report = backup._snapshot_report

    def change(expanded, databases, files, **kwargs):
        result = report(expanded, databases, files, **kwargs)
        if expanded.name.startswith('.snapshot-expand-'):
            with closing(storage._connect(expanded / 'runtime.sqlite3', writable=True)) as db:
                db.execute('DELETE FROM dispatches')
        return result

    monkeypatch.setattr(backup, '_snapshot_report', change)
    with pytest.raises(backup.SafetyBlocked, match='snapshot view changed during reporting'):
        backup.drill_restore(root)
    monkeypatch.setattr(backup, '_snapshot_report', report)
    assert backup.verify_backup(root)['valid']
