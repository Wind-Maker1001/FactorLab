"""Restoration rejects corrupt bundles, escaping paths, and overwrites."""
import importlib.util
from pathlib import Path
import zipfile

import pytest


SPEC = importlib.util.spec_from_file_location(
    'history_archive', Path(__file__).parents[2] / 'tools/evidence/history_archive.py')
archive = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(archive)


@pytest.mark.parametrize('name', ['../escape.json', '/escape.json'])
def test_restore_rejects_escaping_path(tmp_path, name):
    bundle = tmp_path / 'history.zip'
    with zipfile.ZipFile(bundle, 'w') as stream:
        stream.writestr(name, b'{}')
    with pytest.raises(ValueError, match='Unsafe archive path'):
        archive.restore(bundle, [{'path': name}], tmp_path / 'restored')


def test_restore_rejects_corrupt_content(tmp_path):
    bundle = tmp_path / 'history.zip'
    with zipfile.ZipFile(bundle, 'w') as stream:
        stream.writestr('result.json', b'bad')
    rows = [{'path': 'result.json', 'bytes': 3, 'sha256': archive.digest(b'old')}]
    with pytest.raises(ValueError, match='integrity failure'):
        archive.restore(bundle, rows, tmp_path / 'restored')
    assert not (tmp_path / 'restored/result.json').exists()


def test_restore_preserves_existing_file(tmp_path):
    bundle = tmp_path / 'history.zip'
    with zipfile.ZipFile(bundle, 'w') as stream:
        stream.writestr('result.json', b'new')
    destination = tmp_path / 'restored'
    destination.mkdir()
    (destination / 'result.json').write_bytes(b'old')
    rows = [{'path': 'result.json', 'bytes': 3, 'sha256': archive.digest(b'new')}]
    with pytest.raises(FileExistsError):
        archive.restore(bundle, rows, destination)
    assert (destination / 'result.json').read_bytes() == b'old'
