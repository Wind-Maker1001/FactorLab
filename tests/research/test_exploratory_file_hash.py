"""Byte identities remain streaming and independent across operations."""

import hashlib
from pathlib import Path

import pytest

from factorlab.exploratory.contract import sha256_file


@pytest.mark.parametrize("size", [0, 2 * 1024 * 1024 + 17])
def test_file_hash_streams_original_bytes(tmp_path, monkeypatch, size):
    path = tmp_path / "artifact.bin"
    content = (bytes(range(256)) * (size // 256 + 1))[:size]
    path.write_bytes(content)
    expected = hashlib.sha256(content).hexdigest()

    def read_bytes(_):
        pytest.fail("file identity must not construct a whole-file byte copy")

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    assert sha256_file(str(path)) == expected
    path.write_bytes(b"new version")
    assert sha256_file(path) == hashlib.sha256(b"new version").hexdigest()
    path.unlink()
    with pytest.raises(FileNotFoundError):
        sha256_file(path)
