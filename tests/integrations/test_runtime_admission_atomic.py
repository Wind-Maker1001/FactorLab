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




@pytest.mark.parametrize('independent_parent', [False, True])
def test_migrate_real_probe_combines_deferred_method_and_measured_parent(
        tmp_path, monkeypatch, independent_parent):
    import shutil
    import sys
    from factorlab.strategies.loader import SOURCE_ROOT
    from factorlab.strategies.package import build_package, install_package
    from factorlab.integrations.alpaca import cloud_runtime

    manifest, release = package(tmp_path)
    source = tmp_path / 'source-2'
    strategy = source / 'strategy.py'
    strategy.write_text(strategy.read_text() + '''
from factorlab.contract_fixture import Preparation
from factorlab.factors.market import funding_sum
''' + ('import factorlab.factors\n' if independent_parent else ''))
    release, manifest = install_package(
        _combined_archive(tmp_path, source, manifest, build_package), tmp_path / 'releases')
    roots = []
    for name in ('previous', 'replacement'):
        root = tmp_path / name
        shutil.copytree(SOURCE_ROOT / 'factorlab', root / 'factorlab',
                        ignore=shutil.ignore_patterns('__pycache__'))
        (root / 'factorlab' / 'contract_fixture.py').write_text('''
class Preparation:
    def read_partition(self):
        from factorlab.contract_absent import read_partition
        return read_partition()
''')
        roots.append(root)
    parent = roots[1] / 'factorlab' / 'factors' / '__init__.py'
    parent.write_text(parent.read_text(encoding='utf-8') + '\nCONTRACT_PARENT_REVISION = 2\n', encoding='utf-8')
    database = tmp_path / 'deployments.sqlite3'
    real_probe = migration.probe
    real_check_output = migration.subprocess.check_output
    scripts = tmp_path / 'probe-scripts'
    scripts.mkdir()
    script_count = 0

    def file_script(args, **kwargs):
        nonlocal script_count
        if '-c' in args:
            position = args.index('-c')
            script = scripts / f'probe-{script_count}.py'
            script_count += 1
            script.write_text(args[position + 1], encoding='utf-8')
            args = [*args[:position], str(script), *args[position + 2:]]
        return real_check_output(args, **kwargs)

    monkeypatch.setattr(migration.subprocess, 'check_output', file_script)
    before = real_probe(sys.executable, release, source_root=roots[0])
    with closing(DeploymentStore(database)) as registry:
        registry.register_package(manifest)
        registry.register_instance(binding('one'))
        registry.db.execute('UPDATE instance_deployment SET active=?,stable=? WHERE instance_id=?',
                            (manifest['package_id'], manifest['package_id'], 'one'))
        registry.db.execute('INSERT INTO instance_runtime_bindings VALUES(?,?,?)',
                            ('one', manifest['package_id'], dumps(before['binding'])))
        registry.db.commit()
    monkeypatch.setattr(cloud_runtime, 'private_root', lambda root: root)
    monkeypatch.setattr(cloud_runtime, 'owner_lock', lambda root: nullcontext())
    calls = []

    def selected_probe(python, package_path, **options):
        root = roots[0] if str(python) == 'previous-runtime' else roots[1]
        proof = real_probe(sys.executable, package_path, source_root=root, **options)
        calls.append(proof)
        return proof

    monkeypatch.setattr(migration, 'probe', selected_probe)
    # The non-Linux entrypoint runs the same full transactional migration without
    # Linux artifact-publication locks; the probes and compatibility remain real.
    monkeypatch.setattr(migration.sys, 'platform', 'win32')
    if independent_parent:
        with pytest.raises(ValueError, match='compute_sources'):
            migration.migrate(tmp_path, 'previous-runtime', market='alpaca', releases=tmp_path / 'releases')
    else:
        first = migration.migrate(tmp_path, 'previous-runtime', market='alpaca', releases=tmp_path / 'releases')
        assert first[0]['admission_created']
        second = migration.migrate(tmp_path, 'previous-runtime', market='alpaca', releases=tmp_path / 'releases')
        assert not second[0]['admission_created']
        assert calls[0]['sources'] != calls[1]['sources']
        assert calls[0]['compute_sources'] == calls[1]['compute_sources']
        assert any('contract_absent' in key for key in calls[0]['sources'])
    with closing(DeploymentStore(database)) as registry:
        assert registry.db.execute('SELECT binding FROM instance_runtime_bindings').fetchone()[0] == dumps(before['binding'])
        assert registry.db.execute('SELECT COUNT(*) FROM instance_runtime_admissions').fetchone()[0] == (0 if independent_parent else 1)


def _combined_archive(tmp_path, source, manifest, build_package):
    archive = tmp_path / 'combined.zip'
    build_package(source, manifest, archive)
    return archive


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
