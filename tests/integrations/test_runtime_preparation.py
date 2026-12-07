import json
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

import pytest

from factorlab.strategies import runtime_migration as migration
from factorlab.strategies import runtime_evidence


@pytest.mark.skipif(__import__('sys').platform != 'linux', reason='Linux kernel generations')
def test_generation_rejects_restored_mtime_and_replaced_files(tmp_path):
    import os
    file = tmp_path / 'runtime.py'
    file.write_text('old')
    previous = file.stat()
    generation = runtime_evidence.artifact_generation([tmp_path])
    file.write_text('new')
    os.utime(file, ns=(previous.st_atime_ns, previous.st_mtime_ns))
    assert not runtime_evidence.publication_is_immutable([tmp_path])
    generation = runtime_evidence.artifact_generation([tmp_path])
    replacement = tmp_path / 'replacement'
    replacement.write_text('new')
    os.replace(replacement, file)
    with pytest.raises(ValueError, match='artifacts changed'):
        runtime_evidence.require_artifacts(generation, [tmp_path])


@pytest.mark.skipif(__import__('sys').platform != 'linux', reason='Linux kernel generations')
def test_generation_includes_symlink_target_and_namespace(tmp_path):
    target = tmp_path / 'target'
    target.mkdir()
    (target / 'library.so').write_bytes(b'one')
    link = tmp_path / 'venv'
    link.symlink_to(target, target_is_directory=True)
    generation = runtime_evidence.artifact_generation([link])
    other = tmp_path / 'other'
    other.mkdir()
    (other / 'library.so').write_bytes(b'two')
    link.unlink()
    link.symlink_to(other, target_is_directory=True)
    with pytest.raises(ValueError, match='artifacts changed'):
        runtime_evidence.require_artifacts(generation, [link])


@pytest.mark.skipif(__import__('sys').platform != 'linux', reason='Linux publication boundary')
def test_bytecode_caches_are_included_in_publication_and_generation(tmp_path, monkeypatch):
    cache = tmp_path / '__pycache__'
    cache.mkdir()
    bytecode = cache / 'runtime.cpython-313.pyc'
    bytecode.write_bytes(b'old')
    generation = runtime_evidence.artifact_generation([tmp_path])
    assert str(cache) in generation
    assert str(bytecode) in generation
    replacement = tmp_path / 'replacement.pyc'
    replacement.write_bytes(b'new')
    replacement.replace(bytecode)
    with pytest.raises(ValueError, match='artifacts changed'):
        runtime_evidence.require_artifacts(generation, [tmp_path])
    monkeypatch.setattr(runtime_evidence.os, 'geteuid', lambda: 1000)
    original = Path.lstat

    def ownership(path):
        info = original(path)
        return SimpleNamespace(st_uid=1000 if path == bytecode else 0,
                               st_mode=info.st_mode & ~0o022)

    monkeypatch.setattr(Path, 'lstat', ownership)
    assert not runtime_evidence.publication_is_immutable([tmp_path])


def test_batch_root_folding_preserves_lexical_aliases(monkeypatch):
    paths = {
        '/opt/releases/old/venv',
        '/opt/releases/old/venv/lib/python3.13/site-packages',
        '/opt/current/venv/bin/python',
        '/opt/current/venv/lib/python3.13/site-packages/../../../bin/pip',
        '/opt/python/bin/python3',
        '/opt/python/lib/python3.13',
        '/opt/python/lib/python3.13/os.py',
        '/state/packages/one',
        '/state/packages/one/manifest.json',
        '/state/packages/two',
    }
    paths.update('/opt/current/venv/lib/python3.13/site-packages/mod' + str(n) + '.py'
                 for n in range(200))
    expected = []
    for path in sorted(paths, key=lambda value: (len(PurePosixPath(value).parts), value)):
        if not any(PurePosixPath(parent) in PurePosixPath(path).parents for parent in expected):
            expected.append(path)

    def check_output(command, **kwargs):
        script = command[command.index('-c') + 1]
        folding = script[script.index('ordered = sorted(roots,'):script.index('started = perf_counter()')]
        namespace = dict(roots=paths, Path=PurePosixPath)
        exec(folding, namespace)
        assert namespace['roots'] == expected
        assert '/opt/current/venv/bin/python' in namespace['roots']
        assert '/opt/python/bin/python3' in namespace['roots']
        assert '/state/packages/one/manifest.json' not in namespace['roots']
        return '{"immutable": false}'

    monkeypatch.setattr(migration.subprocess, 'check_output', check_output)
    migration.probe_batch('python', [])


def test_prepared_proof_rehydrates_shared_environment_and_checks_market(tmp_path, monkeypatch):
    folder = tmp_path / 'runtime-admissions'
    folder.mkdir()
    path = folder / 'proof.json'
    package = dict(manifest={'package_id': 'p'}, binding=dict(package_id='p', runtime_sha256='r'), sources={})
    batch = dict(packages=[package], dependencies={'native': 'bytes'}, interpreter={'executable': 'bytes'})
    path.write_text(json.dumps(dict(proof=dict(active={}, market='binance', previous=batch, replacement=batch))))
    monkeypatch.setattr(migration, '_market', lambda root, market: (tmp_path, None, None))
    prepared = migration.read_preparation(tmp_path, path, market='binance')
    assert prepared['pairs']['p'][0]['dependencies'] == {'native': 'bytes'}
    with pytest.raises(ValueError, match='market changed'):
        migration.read_preparation(tmp_path, path, market='alpaca')


def test_proof_cannot_be_taken_from_another_account(tmp_path, monkeypatch):
    (tmp_path / 'runtime-admissions').mkdir()
    other = tmp_path / 'other.json'
    other.write_text('{}')
    monkeypatch.setattr(migration, '_market', lambda root, market: (tmp_path, None, None))
    with pytest.raises(ValueError, match='account state root'):
        migration.read_preparation(tmp_path, other, market='binance')
