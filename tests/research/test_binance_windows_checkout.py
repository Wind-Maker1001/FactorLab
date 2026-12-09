"""Nested Windows Git checkout of an independently constructed snapshot."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

from factorlab.integrations.binance import Reader


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows Git path-length regression')
def test_nested_checkout_and_snapshot_replay(tmp_path):
    from factorlab.data.evidence import json_bytes, sha256
    from factorlab.integrations.binance.market import bars
    from factorlab.integrations.binance.store import publish

    source = tmp_path / 'source'
    source.mkdir()
    archive = Path('snap')
    pending = source / archive / 'pending'
    (pending / 'requests').mkdir(parents=True)
    payload = b'{"synthetic":true}'
    digest = sha256(payload)
    (pending / 'raw').mkdir()
    (pending / 'raw' / (digest + '.bin')).write_bytes(payload)
    receipt = dict(raw_path='raw/' + digest + '.bin', sha256=digest,
                   url='https://example.invalid/synthetic')
    (pending / 'requests' / ('a' * 32 + '.json')).write_bytes(json_bytes(receipt))
    publish(source / archive, pending,
            {'bars': bars([], 0, 86400000, 86400000, 86400000)},
            dict(contract={'underlying': None}, acquired_at='2025-01-02T00:00:00Z',
                 range={'start_ms': 0, 'end_ms': 86400000}, integrity={}))

    def git(directory, *args):
        return subprocess.check_output(
            ['git', '-c', 'core.longpaths=false', '-c', 'core.autocrlf=false',
             '-C', str(directory), *args], text=True,
        ).strip()

    git(source, 'init')
    git(source, 'add', '--', str(archive))
    git(source, '-c', 'user.name=Snapshot Test', '-c', 'user.email=test@example.invalid',
        '-c', 'commit.gpgsign=false', 'commit', '-m', 'synthetic snapshot')
    repo = tmp_path / ('candidate-' + 'x' * (140 - len(str(tmp_path)) - 11))
    repo.mkdir()
    git(repo, 'init')
    git(repo, 'remote', 'add', 'origin', source.as_uri())
    subject = git(source, 'rev-parse', 'HEAD')
    git(repo, 'fetch', '--no-tags', '--depth=1', 'origin', subject)
    git(repo, 'sparse-checkout', 'set', '--no-cone', '/snap/')
    git(repo, 'checkout', '--detach', subject)

    files = list((repo / archive).rglob('*'))
    assert max(len(str(path)) for path in files) < 260
    old_receipt = (repo / archive / 'nvdausdt/runs' / ('a' * 32)
                   / 'requests' / ('b' * 64 + '-' + 'c' * 32 + '.json'))
    assert len(str(old_receipt)) >= 260
    reader = Reader(repo / archive)
    assert reader.verify_raw() == 1
    assert len(reader.read('bars').data) == 0
    receipts = [json.loads(path.read_text())
                for path in (reader.root / 'requests').glob('*.json')]
    assert receipts == reader.manifest['raw_receipts']
