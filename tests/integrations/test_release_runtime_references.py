"""Release deletion consumes durable runtime pins rather than a cached inventory."""
from contextlib import closing
import json
from pathlib import Path
import sys

import pytest

from factorlab.strategies import runtime_migration as migration
from factorlab.strategies.deployment import DeploymentStore
from factorlab.trading.storage import dumps
from tools.release_retention import deployment_references, prune_releases, release_plan
from test_release_retention import release


def collector(tmp_path, monkeypatch):
    state = tmp_path / 'state'
    state.mkdir()
    proc = tmp_path / 'proc'
    proc.mkdir()
    monkeypatch.setattr('tools.release_retention.subprocess.check_output', lambda *_, **__: '')
    return state, lambda roots: deployment_references(
        roots, states=[('binance', state)], proc=proc)


@pytest.mark.skipif(sys.platform != 'linux', reason='Actual Linux preparation/reference locks')
def test_preparation_pins_prevent_deletion_until_explicit_abandonment(tmp_path, monkeypatch):
    state, collect = collector(tmp_path, monkeypatch)
    root = tmp_path / 'releases'
    old = release(root, 'old-python')
    candidate = release(root, 'candidate-source')
    unrelated = release(root, 'unrelated')
    records = state / 'runtime-admissions'
    records.mkdir()
    record = records / 'preparation.json'
    record.write_text(json.dumps(dict(status='preparing', market='binance',
        paths=[str(old), str(candidate)], references=[])))
    with migration.runtime_reference_lock(state):
        plan = release_plan([root], collect([root]))
        assert {Path(item['path']) for item in plan['keep']} == {old, candidate}
        assert plan['remove'] == [str(unrelated)]
        with pytest.raises(ValueError, match='referenced'):
            prune_releases([root], [unrelated, candidate], references=lambda: collect([root]))
    assert (unrelated / 'source.py').read_text() == unrelated.name
    migration.abandon_preparation(state, record, market='binance')
    with migration.runtime_reference_lock(state):
        receipt = prune_releases([root], [candidate], references=lambda: collect([root]))
    assert receipt['removed'] == [str(candidate)]
    assert (old / 'source.py').read_text() == old.name
    assert (unrelated / 'source.py').read_text() == unrelated.name


def test_missing_historical_mapping_refuses_all_approved_orphans(tmp_path, monkeypatch):
    state, collect = collector(tmp_path, monkeypatch)
    root = tmp_path / 'releases'
    orphan = release(root, 'orphan')
    with closing(DeploymentStore(state / 'strategy-deployment.sqlite3')) as registry:
        registry.db.execute('INSERT INTO instance_runtime_bindings VALUES(?,?,?)',
            ('original-instance', 'original-package', dumps(dict(runtime_sha256='unmapped-history'))))
        registry.db.commit()
    with pytest.raises(ValueError, match='unmapped-history'):
        prune_releases([root], [orphan], references=lambda: collect([root]))
    assert (orphan / 'source.py').read_text() == orphan.name
