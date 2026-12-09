"""Preserve the research publisher's byte and failure contracts."""
import json
import os
from pathlib import Path

import pytest

from factorlab._filesystem import save


def original_save(path, value):
    path = Path(path)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    temporary.replace(path)


@pytest.mark.parametrize('value', [None, {'中文': ['é', 1, 1.0, True, None]}, [1, {'a': []}]])
def test_published_bytes_match_original(tmp_path, value):
    old, new = tmp_path / 'old.json', tmp_path / 'new.json'
    for writer, path in ((original_save, old), (save, new)):
        path.write_bytes(b'previous')
        writer(path, value)
        assert not path.with_suffix('.json.tmp').exists()
    assert new.read_bytes() == old.read_bytes()


@pytest.mark.parametrize('value,error', [(float('nan'), ValueError), ({'bad': object()}, TypeError)])
def test_encoding_failure_preserves_target_and_existing_temporary(tmp_path, value, error):
    for writer, name in ((original_save, 'old'), (save, 'new')):
        path = tmp_path / (name + '.json')
        temporary = path.with_suffix('.json.tmp')
        path.write_bytes(b'previous')
        temporary.write_bytes(b'unpublished')
        with pytest.raises(error):
            writer(path, value)
        assert path.read_bytes() == b'previous'
        assert temporary.read_bytes() == b'unpublished'


@pytest.mark.parametrize('operation', ['write_text', 'replace'])
def test_io_errors_propagate_without_replacing_target(tmp_path, monkeypatch, operation):
    def fail(*args, **kwargs):
        raise PermissionError('publication denied')

    paths = [tmp_path / 'old.json', tmp_path / 'new.json']
    for path in paths:
        path.write_bytes(b'previous')
    monkeypatch.setattr(Path, operation, fail)
    for writer, path in zip((original_save, save), paths):
        with pytest.raises(PermissionError, match='publication denied'):
            writer(path, {'value': 1})
        assert path.read_bytes() == b'previous'
        temporary = path.with_suffix('.json.tmp')
        if operation == 'replace':
            assert temporary.read_bytes() == (json.dumps({'value': 1}, indent=2) + '\n').replace('\n', os.linesep).encode('utf-8')
        else:
            assert not temporary.exists()
