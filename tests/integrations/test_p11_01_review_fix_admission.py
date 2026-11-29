from contextlib import nullcontext
from copy import deepcopy
import json
import sqlite3
from types import SimpleNamespace

import pytest

from tools import migrate_p11_01_runtime as migration


@pytest.fixture
def transition():
    return json.loads(migration.REVIEW_FIX_TRANSITION_FILE.read_text())


def probes(transition, package):
    manifest = {'package_id': package}
    previous = dict(manifest=manifest, binding=dict(package_id=package, runtime_sha256='old'),
                    sources={name: pair['previous'] for name, pair in transition['source_pairs'].items()},
                    dependencies={'numpy': 'unchanged'}, interpreter={'stdlib': 'unchanged'})
    replacement = deepcopy(previous)
    replacement['binding']['runtime_sha256'] = 'new'
    replacement['sources'] = {name: pair['replacement']
                              for name, pair in transition['source_pairs'].items()}
    return previous, replacement, manifest


@pytest.mark.parametrize('package', migration.REVIEW_FIX_PACKAGES.values())
def test_exact_bugfix_endpoints_admit_each_existing_package(transition, package):
    result = migration.qualify(*probes(transition, package), set(), set(), transition,
                               review_fixes=True)
    assert result['kind'] == 'P11_01_REVIEW_FIX_TRANSITION'


@pytest.mark.parametrize('defect', ['endpoint', 'compute_import', 'dependency', 'package', 'reverse'])
def test_bugfix_transition_rejects_unqualified_identity(transition, defect):
    previous, replacement, manifest = probes(transition, migration.PACKAGES['V69_CAUSAL'])
    closure = set()
    if defect == 'endpoint':
        replacement['sources'][next(iter(transition['source_pairs']))] = 'unreviewed'
    elif defect == 'compute_import':
        closure.add('factorlab.trading.capital')
    elif defect == 'dependency':
        replacement['dependencies']['numpy'] = 'changed'
    elif defect == 'package':
        manifest['package_id'] = 'other'
    else:
        previous, replacement = replacement, previous
    with pytest.raises(ValueError):
        migration.qualify(previous, replacement, manifest, set(), closure, transition,
                          review_fixes=True)


@pytest.mark.parametrize('failure', ['last_probe', 'cash_policy', 'population', 'frozen_input'])
def test_all_four_instances_are_checked_before_any_admission(tmp_path, monkeypatch, transition, failure):
    admissions, closed = [], []
    population = dict(migration.REVIEW_FIX_PACKAGES)
    if failure == 'population':
        population.pop('P11-01-LONG-SHORT')
    with sqlite3.connect(tmp_path / 'portfolio.sqlite3') as db:
        db.execute('CREATE TABLE portfolio_risk_config(payload TEXT)')
        policy = {'P11-01-LONG-SHORT': {}}
        if failure == 'cash_policy':
            policy['V69_CAUSAL'] = {}
        db.execute('INSERT INTO portfolio_risk_config VALUES(?)',
                   (json.dumps({'limits': {'equity_margin': policy}}),))

    class View:
        def __init__(self, owner):
            self.instance_id = owner
        def pending(self):
            return None
        def activation_callback(self):
            return None
        def manifest(self, package):
            return {'package_id': package}
        def admit_runtime_upgrade(self, *args):
            admissions.append(self.instance_id)
        def close(self):
            closed.append(self.instance_id)

    class Registry:
        db = SimpleNamespace(execute=lambda _: population.items())
        def for_instance(self, owner):
            return View(owner)
        def close(self):
            pass

    calls = 0
    def probe(python, package):
        nonlocal calls
        calls += 1
        if failure == 'last_probe' and calls == 8:
            raise ValueError('unqualified final instance')
        return probes(transition, package.name)[(calls - 1) % 2], set()

    def drained(*args):
        if failure == 'frozen_input':
            raise ValueError('uncommitted frozen input')

    monkeypatch.setattr(migration, 'private_root', lambda root: root)
    monkeypatch.setattr(migration, 'owner_lock', lambda _: nullcontext())
    monkeypatch.setattr(migration, 'DeploymentStore', lambda _: Registry())
    monkeypatch.setattr(migration, 'probe', probe)
    monkeypatch.setattr(migration, '_events', lambda *args: ())
    monkeypatch.setattr(migration, 'require_drained', drained)
    with pytest.raises(ValueError):
        migration.migrate(tmp_path, 'previous-python', review_fixes=True)
    assert admissions == []
    if failure == 'last_probe':
        assert len(closed) == 4
