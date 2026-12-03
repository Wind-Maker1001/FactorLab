from contextlib import closing, nullcontext
import json
import sys

import pytest

from factorlab.strategies import runtime_migration as migration
from factorlab.strategies.deployment import DeploymentStore
from factorlab.trading.storage import dumps


def test_retention_pins_cross_release_paths_and_reports_unresolved_bindings(tmp_path, monkeypatch):
    database = tmp_path / 'deployment.sqlite3'
    monkeypatch.setattr(migration, '_market', lambda root, market: (tmp_path, database, None))
    with closing(DeploymentStore(database)) as registry:
        registry.db.execute('INSERT INTO instance_runtime_bindings VALUES(?,?,?)',
            ('one', 'package', dumps(dict(runtime_sha256='historical'))))
        registry.db.execute('INSERT INTO instance_runtime_admissions VALUES(?,?,?,?,?)',
            ('one', 'package', 'candidate', 'historical', 0))
        registry.db.commit()
    folder = tmp_path / 'runtime-admissions'
    folder.mkdir()
    paths = ['/releases/interpreter/venv/bin/python', '/releases/source/src']
    record = folder / 'reference.json'
    record.write_text(json.dumps(dict(paths=paths, references=[dict(runtime_sha256='historical')])))
    result = migration.runtime_references(tmp_path, market='binance')
    assert result == dict(paths=sorted(paths), unresolved_runtime_sha256=['candidate'])
    record.write_text(json.dumps(dict(paths=paths, references=[dict(runtime_sha256='historical'),
                                                             dict(runtime_sha256='candidate')])))
    assert migration.runtime_references(tmp_path, market='binance')['unresolved_runtime_sha256'] == []


@pytest.mark.skipif(sys.platform != 'linux', reason='Linux retention publication lock')
def test_reference_publication_excludes_retention_contender(tmp_path):
    import fcntl
    with migration.runtime_reference_lock(tmp_path):
        with (tmp_path / 'runtime-admissions.lock').open('a') as contender:
            with pytest.raises(BlockingIOError):
                fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
    with (tmp_path / 'runtime-admissions.lock').open('a') as contender:
        fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(contender, fcntl.LOCK_UN)


@pytest.mark.skipif(sys.platform != 'linux', reason='Linux preparation operation lock')
def test_abandonment_excludes_active_operations_and_invalidates_saved_proof(tmp_path, monkeypatch):
    monkeypatch.setattr(migration, '_market', lambda root, market:
                        (tmp_path, tmp_path / 'deployment.sqlite3', nullcontext))
    folder = tmp_path / 'runtime-admissions'
    folder.mkdir()
    path = folder / 'preparation.json'
    path.write_text(json.dumps(dict(status='preparing', market='binance',
                                   paths=['/old/venv', '/new/source'], references=[])))
    with migration._preparation_operation(tmp_path, 'binance'):
        with pytest.raises(BlockingIOError):
            migration.abandon_preparation(tmp_path, path, market='binance')
        assert migration.runtime_references(tmp_path, market='binance')['paths']
    with pytest.raises(ValueError, match='market changed'):
        migration.abandon_preparation(tmp_path, path, market='alpaca')
    foreign = tmp_path / 'foreign.json'
    foreign.write_text(path.read_text())
    with pytest.raises(ValueError, match='account state root'):
        migration.abandon_preparation(tmp_path, foreign, market='binance')
    migration.abandon_preparation(tmp_path, path, market='binance')
    assert migration.runtime_references(tmp_path, market='binance')['paths'] == []
    with pytest.raises(ValueError, match='abandoned'):
        migration.read_preparation(tmp_path, path, market='binance')
    with pytest.raises(ValueError, match='abandoned'):
        migration.admit(tmp_path, dict(reference_path=path), market='binance')
    migration.abandon_preparation(tmp_path, path, market='binance')
    path.write_text(json.dumps(dict(status='admitted', market='binance', paths=['/historical'], references=[])))
    with pytest.raises(ValueError, match='uncommitted'):
        migration.abandon_preparation(tmp_path, path, market='binance')
    assert migration.runtime_references(tmp_path, market='binance')['paths'] == ['/historical']
