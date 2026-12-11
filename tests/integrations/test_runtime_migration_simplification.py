from contextlib import closing
from copy import deepcopy

import pytest

from factorlab.strategies import runtime_migration as migration
from test_runtime_admission_atomic import prepared_batch
from test_strategy_management_v2 import binding
from factorlab.strategies.deployment import DeploymentStore
from factorlab.trading.storage import dumps


@pytest.mark.parametrize('shared, expected', [(True, 1), (False, 2)])
def test_batch_witness_verification_counts(tmp_path, monkeypatch, shared, expected):
    _, prepared = prepared_batch(tmp_path, monkeypatch)
    previous = prepared['previous']
    previous.update(roots=['runtime'], environment_roots=['environment'])
    prepared['replacement'] = previous if shared else deepcopy(previous)
    calls = []
    monkeypatch.setattr(migration.runtime_evidence, 'publication_is_immutable',
                        lambda roots: calls.append(('immutable', roots)) or True)
    monkeypatch.setattr(migration.runtime_evidence, 'require_artifacts',
                        lambda generation, roots: calls.append(('artifacts', roots)))
    migration.admit(tmp_path, prepared, market='alpaca')
    assert [kind for kind, _ in calls].count('immutable') == expected
    assert [kind for kind, _ in calls].count('artifacts') == expected


def test_admission_measures_state_once_across_four_owners(tmp_path, monkeypatch):
    database, prepared = prepared_batch(tmp_path, monkeypatch)
    package_id = next(iter(prepared['pairs']))
    old, new = prepared['pairs'][package_id]
    state = {'checkpoint': 'unchanged'}
    old['contract'] = new['contract'] = {'state': state}
    with closing(DeploymentStore(database)) as registry:
        for owner in ('three', 'four'):
            registry.register_instance(binding(owner))
            registry.db.execute('UPDATE instance_deployment SET active=?,stable=? WHERE instance_id=?',
                                (package_id, package_id, owner))
            registry.db.execute('INSERT INTO instance_runtime_bindings VALUES(?,?,?)',
                                (owner, package_id, dumps(old['binding'])))
        registry.db.commit()
        prepared['active'] = migration._active(registry)
    calls = []
    monkeypatch.setattr(migration.runtime_contract, 'measure_state',
                        lambda path: calls.append(path) or dict(state, payloads=[]))
    monkeypatch.setattr(migration, '_require_transition', lambda *args: None)
    monkeypatch.setattr(migration, 'require_drained', lambda *args, **kwargs: None)
    result = migration.admit(tmp_path, prepared, market='alpaca')
    assert len(result) == 4
    assert calls == [database]
