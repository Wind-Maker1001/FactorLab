from contextlib import closing, nullcontext
from copy import deepcopy
import json

import pytest

from factorlab.strategies.deployment import DeploymentStore
from factorlab.strategies import runtime_migration as migration
from factorlab.trading.storage import dumps
from test_strategy_management_v2 import binding, package


def prepared_batch(tmp_path, monkeypatch):
    manifest, _ = package(tmp_path)
    database = tmp_path / 'deployments.sqlite3'
    old = dict(package_id=manifest['package_id'], runtime_sha256='old')
    new = dict(old, runtime_sha256='new')
    with closing(DeploymentStore(database)) as registry:
        registry.register_package(manifest)
        for owner in ('one', 'two'):
            registry.register_instance(binding(owner))
            registry.db.execute('UPDATE instance_deployment SET active=?,stable=? WHERE instance_id=?',
                (manifest['package_id'], manifest['package_id'], owner))
            registry.db.execute('INSERT INTO instance_runtime_bindings VALUES(?,?,?)',
                (owner, manifest['package_id'], dumps(old)))
        registry.db.commit()
        active = migration._active(registry)
    path = tmp_path / 'preparation.json'
    path.write_text(json.dumps(dict(paths=[], references=[], proof={})))
    monkeypatch.setattr(migration, '_market', lambda root, market: (tmp_path, database, nullcontext))
    monkeypatch.setattr(migration.runtime_evidence, 'require_artifacts', lambda *args: None)
    monkeypatch.setattr(migration, '_events', lambda *args: [])
    # Pin publication is independent of the platform-specific file lock here;
    # Linux generation/locking behavior has separate real-filesystem coverage.
    monkeypatch.setattr(migration, 'runtime_reference_lock', lambda root: nullcontext())
    monkeypatch.setattr(migration, '_preparation_operation', lambda root, market: nullcontext())
    before = dict(manifest=manifest, binding=old, sources={}, dependencies={}, interpreter={})
    after = dict(before, binding=new)
    batch = dict(generation={}, roots=[])
    prepared = dict(active=active, previous=batch, replacement=batch,
        pairs={manifest['package_id']: (before, after)}, releases=str(tmp_path / 'releases'), reference_path=path)
    return database, prepared


def test_batch_admission_rolls_back_earlier_instances_on_late_failure(tmp_path, monkeypatch):
    database, prepared = prepared_batch(tmp_path, monkeypatch)
    original = DeploymentStore.admit_runtime_upgrade

    def fail_second(self, *args):
        if self.instance_id == 'two':
            raise ValueError('second admission failed')
        return original(self, *args)

    monkeypatch.setattr(DeploymentStore, 'admit_runtime_upgrade', fail_second)
    with pytest.raises(ValueError, match='second admission failed'):
        migration.admit(tmp_path, prepared, market='alpaca')
    with closing(DeploymentStore(database)) as registry:
        assert registry.db.execute('SELECT COUNT(*) FROM instance_runtime_admissions').fetchone()[0] == 0


def test_population_change_invalidates_preparation(tmp_path, monkeypatch):
    database, prepared = prepared_batch(tmp_path, monkeypatch)
    package_id = next(iter(prepared['pairs']))
    with closing(DeploymentStore(database)) as registry:
        registry.register_instance(binding('three'))
        registry.db.execute('UPDATE instance_deployment SET active=? WHERE instance_id=?', (package_id, 'three'))
        registry.db.commit()
    with pytest.raises(ValueError, match='population or package binding changed'):
        migration.admit(tmp_path, prepared, market='alpaca')


def test_pending_activation_after_preparation_blocks_all_admissions(tmp_path, monkeypatch):
    database, prepared = prepared_batch(tmp_path, monkeypatch)
    monkeypatch.setattr(DeploymentStore, 'activation_callback', lambda self: {'switch': 'new'})
    with pytest.raises(ValueError, match='fully acknowledged stable instance'):
        migration.admit(tmp_path, prepared, market='alpaca')
    with closing(DeploymentStore(database)) as registry:
        assert registry.db.execute('SELECT COUNT(*) FROM instance_runtime_admissions').fetchone()[0] == 0


def test_successful_batch_retains_original_bindings_and_compacts_proof(tmp_path, monkeypatch):
    database, prepared = prepared_batch(tmp_path, monkeypatch)
    first = migration.admit(tmp_path, prepared, market='alpaca')
    assert all(row['admission_created'] for row in first)
    second = migration.admit(tmp_path, prepared, market='alpaca')
    assert not any(row['admission_created'] for row in second)
    payload = json.loads(prepared['reference_path'].read_text())
    assert 'proof' not in payload
    with closing(DeploymentStore(database)) as registry:
        from factorlab.trading.storage import decode
        bindings = [decode(json.loads(row[0])) for row in registry.db.execute(
            'SELECT binding FROM instance_runtime_bindings')]
    assert all(row['runtime_sha256'] == 'old' for row in bindings)


def test_empty_preparation_rechecks_newly_active_instances(tmp_path, monkeypatch):
    database, previous = prepared_batch(tmp_path, monkeypatch)
    with closing(DeploymentStore(database)) as registry:
        registry.db.execute('UPDATE instance_deployment SET active=NULL,stable=NULL')
        registry.db.commit()
    prepared = migration.prepare(tmp_path, 'unused', market='alpaca')
    assert prepared['active'] == {}
    package_id = next(iter(previous['pairs']))
    with closing(DeploymentStore(database)) as registry:
        registry.db.execute('UPDATE instance_deployment SET active=?,stable=? WHERE instance_id=?',
            (package_id, package_id, 'one'))
        registry.db.commit()
    with pytest.raises(ValueError, match='population or package binding changed'):
        migration.admit(tmp_path, prepared, market='alpaca')


def test_exact_recovery_operator_rolls_back_entire_fleet_on_late_failure(tmp_path, monkeypatch):
    from tools import migrate_p16_04_runtime as operator
    database, prepared = prepared_batch(tmp_path, monkeypatch)
    database = database.rename(tmp_path / 'strategy-deployment.sqlite3')
    package_id = next(iter(prepared['pairs']))
    old, new = prepared['pairs'][package_id]
    owners = ('one', 'two', 'three', 'four')
    with closing(DeploymentStore(database)) as registry:
        for owner in owners[2:]:
            registry.register_instance(binding(owner))
            registry.db.execute('UPDATE instance_deployment SET active=?,stable=? WHERE instance_id=?',
                                (package_id, package_id, owner))
            registry.db.execute('INSERT INTO instance_runtime_bindings VALUES(?,?,?)',
                                (owner, package_id, dumps(old['binding'])))
        registry.db.execute("UPDATE instance_deployment SET checkpoint=?,watermark=?",
                            ('{"preserved":"financial-state"}', 'committed-event'))
        registry.db.commit()
        baseline_bindings = list(registry.db.execute('SELECT * FROM instance_runtime_bindings'))
        baseline_state = list(registry.db.execute('SELECT * FROM instance_deployment'))
    monkeypatch.setattr(operator, 'PACKAGES', dict.fromkeys(owners, package_id))
    monkeypatch.setattr(operator, 'operator_lock', lambda root: nullcontext())
    monkeypatch.setattr(operator, '_events', lambda *args: [])
    monkeypatch.setattr(operator, 'qualify', lambda *args, **kwargs: None)
    monkeypatch.setattr(operator, 'policy_probe', lambda python, *args, **kwargs:
                        (old if python == 'old' else new, set()))
    original = DeploymentStore.admit_runtime_upgrade

    written = []

    def fail_second(self, *args):
        if self.instance_id == 'two':
            assert written
            raise ValueError('second exact admission failed')
        result = original(self, *args)
        written.append(self.instance_id)
        return result

    monkeypatch.setattr(DeploymentStore, 'admit_runtime_upgrade', fail_second)
    with pytest.raises(ValueError, match='second exact admission failed'):
        operator.migrate(tmp_path, 'old', previous_source=tmp_path)
    with closing(DeploymentStore(database)) as registry:
        assert registry.db.execute('SELECT COUNT(*) FROM instance_runtime_admissions').fetchone()[0] == 0
        assert list(registry.db.execute('SELECT * FROM instance_runtime_bindings')) == baseline_bindings
        assert list(registry.db.execute('SELECT * FROM instance_deployment')) == baseline_state
    monkeypatch.setattr(DeploymentStore, 'admit_runtime_upgrade', original)
    admitted = operator.migrate(tmp_path, 'old', previous_source=tmp_path)
    assert len(admitted) == 4 and all(row['admission_created'] for row in admitted)
    replay = operator.migrate(tmp_path, 'old', previous_source=tmp_path)
    assert len(replay) == 4 and not any(row['admission_created'] for row in replay)
    with closing(DeploymentStore(database)) as registry:
        assert registry.db.execute('SELECT COUNT(*) FROM instance_runtime_admissions').fetchone()[0] == 4
        assert list(registry.db.execute('SELECT * FROM instance_runtime_bindings')) == baseline_bindings
        assert list(registry.db.execute('SELECT * FROM instance_deployment')) == baseline_state


def test_package_byte_change_is_reverified_before_admission(tmp_path, monkeypatch):
    _, prepared = prepared_batch(tmp_path, monkeypatch)
    package_id = next(iter(prepared['pairs']))
    source = tmp_path / 'releases' / package_id / 'strategy.py'
    previous = source.stat()
    source.write_bytes(source.read_bytes().replace(b'import os', b'import re'))
    import os
    os.utime(source, ns=(previous.st_atime_ns, previous.st_mtime_ns))
    with pytest.raises(ValueError):
        migration.admit(tmp_path, prepared, market='alpaca')
