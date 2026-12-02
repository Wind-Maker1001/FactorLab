from copy import deepcopy
import sqlite3

import pytest

from tools import migrate_p16_02_runtime as migration


NAME = 'factorlab.trading.capital'


def endpoints():
    manifest = {'package_id': next(iter(migration.PACKAGES.values()))}
    previous = dict(manifest=manifest, binding={'runtime_sha256': 'old', 'config': 'same'},
                    sources={NAME: 'a', 'unchanged': 'fixed'}, dependencies={'numpy': 'same'},
                    interpreter={'python': 'same'})
    replacement = deepcopy(previous)
    replacement['binding']['runtime_sha256'] = 'new'
    replacement['sources'][NAME] = 'b'
    transition = dict(qualification=migration.QUALIFICATION, packages=migration.PACKAGES,
                      previous_closure=['original'], replacement_closure=['original', NAME],
                      source_pairs={NAME: dict(previous='a', replacement='b')})
    return previous, replacement, manifest, transition


def qualify(previous, replacement, manifest, transition):
    migration.qualify(previous, replacement, manifest, {'original'}, {'original', NAME}, transition)


def test_exact_transition_and_original_identity():
    previous, replacement, manifest, transition = endpoints()
    qualify(previous, replacement, manifest, transition)
    assert replacement['sources'][NAME] == 'b'


@pytest.mark.parametrize('field', ['dependencies', 'interpreter', 'binding', 'manifest'])
def test_unqualified_identity_changes_rejected(field):
    previous, replacement, manifest, transition = endpoints()
    replacement[field]['unlisted'] = 'changed'
    with pytest.raises(ValueError):
        qualify(previous, replacement, manifest, transition)


@pytest.mark.parametrize('mutation', ['extra_source', 'wrong_pair', 'missing_pair', 'closure', 'tag', 'population', 'out_of_scope'])
def test_unlisted_transitions_rejected(mutation):
    previous, replacement, manifest, transition = endpoints()
    if mutation == 'extra_source':
        replacement['sources']['factorlab.trading.paper'] = 'new'
    elif mutation == 'wrong_pair':
        transition['source_pairs'][NAME]['replacement'] = 'different'
    elif mutation == 'missing_pair':
        transition['source_pairs'] = {}
    elif mutation == 'closure':
        transition['replacement_closure'] = ['original']
    elif mutation == 'tag':
        transition['qualification'] = 'EQUIVALENT'
    elif mutation == 'population':
        transition['packages'] = {}
    else:
        foreign = 'factorlab.strategies.loader'
        previous['sources'][foreign] = 'before'
        replacement['sources'][foreign] = 'after'
        transition['source_pairs'][foreign] = dict(previous='before', replacement='after')
    with pytest.raises(ValueError):
        qualify(previous, replacement, manifest, transition)


def test_new_module_normalized_only_for_exact_pair():
    previous, replacement, manifest, transition = endpoints()
    previous['sources'].pop(NAME)
    transition['source_pairs'][NAME]['previous'] = None
    qualify(previous, replacement, manifest, transition)


def prepare(tmp_path, monkeypatch, *, failing_second=False):
    with sqlite3.connect(tmp_path / 'strategy-deployment.sqlite3') as db:
        db.execute('CREATE TABLE instance_deployment(instance_id TEXT,active TEXT)')
        db.executemany('INSERT INTO instance_deployment VALUES(?,?)', migration.PACKAGES.items())
    with sqlite3.connect(tmp_path / 'portfolio.sqlite3') as db:
        db.execute('CREATE TABLE portfolio_risk_config(payload TEXT)')
    calls = []
    monkeypatch.setattr(migration.DeploymentStore, 'pending', lambda self: None)
    monkeypatch.setattr(migration.DeploymentStore, 'activation_callback', lambda self: None)
    monkeypatch.setattr(migration.DeploymentStore, 'outstanding', lambda self, package: [])
    monkeypatch.setattr(migration.DeploymentStore, 'manifest', lambda self, package: {'package_id': package})
    monkeypatch.setattr(migration, '_events', lambda *args: ())
    monkeypatch.setattr(migration, 'require_drained', lambda *args: calls.append('drained'))
    previous, replacement, _, transition = endpoints()

    def probe(python, package, *, source_root, **kwargs):
        item = deepcopy(previous if str(source_root) == 'previous' else replacement)
        item['manifest'] = {'package_id': package.name}
        if failing_second and package.name == list(migration.PACKAGES.values())[1]:
            item['dependencies']['unexpected'] = str(source_root)
        return item, {'original'} if str(source_root) == 'previous' else {'original', NAME}

    monkeypatch.setattr(migration, 'policy_probe', probe)
    return calls, transition


def test_check_only_does_not_acquire_lock_or_open_writable_store(tmp_path, monkeypatch):
    calls, transition = prepare(tmp_path, monkeypatch)
    monkeypatch.setattr(migration, 'operator_lock', lambda *_: pytest.fail('lock write during check-only'))
    monkeypatch.setattr(migration.DeploymentStore, '__init__', lambda *a, **k: pytest.fail('schema write during check-only'))
    rows = migration.migrate(tmp_path, 'python', transition, previous_source='previous',
                             replacement_source='replacement', check_only=True)
    assert len(rows) == 2
    assert all(row['check_only'] for row in rows)
    assert calls == ['drained', 'drained']


def test_all_instances_qualified_before_any_admission(tmp_path, monkeypatch):
    calls, transition = prepare(tmp_path, monkeypatch, failing_second=True)
    from contextlib import nullcontext
    monkeypatch.setattr(migration, 'operator_lock', lambda *_: nullcontext())
    monkeypatch.setattr(migration.DeploymentStore, '__init__', lambda *a, **k: pytest.fail('write before all validation'))
    with pytest.raises(ValueError, match='dependencies'):
        migration.migrate(tmp_path, 'python', transition, previous_source='previous',
                          replacement_source='replacement')
    assert calls == ['drained', 'drained']


def test_admission_uses_existing_api_after_both_preflights_under_lock(tmp_path, monkeypatch):
    calls, transition = prepare(tmp_path, monkeypatch)
    from contextlib import contextmanager

    @contextmanager
    def lock(_):
        calls.append('locked')
        yield
        calls.append('unlocked')

    monkeypatch.setattr(migration, 'operator_lock', lock)
    monkeypatch.setattr(migration.DeploymentStore, '__init__', lambda self, *a, **k: None)
    monkeypatch.setattr(migration.DeploymentStore, 'for_instance', lambda self, owner: type(
        'View', (), dict(close=lambda self: None, admit_runtime_upgrade=lambda self, *args:
                        calls.append(('admit', owner)) or True))())
    # The writable object has no connection in this focused API boundary test.
    original_close = migration.DeploymentStore.close
    monkeypatch.setattr(migration.DeploymentStore, 'close',
                        lambda self: original_close(self) if hasattr(self, 'db') else None)
    rows = migration.migrate(tmp_path, 'python', transition, previous_source='previous',
                             replacement_source='replacement')
    assert all(row['admission_created'] for row in rows)
    assert calls == ['locked', 'drained', 'drained',
                     *[('admit', owner) for owner in sorted(migration.PACKAGES)], 'unlocked']


@pytest.mark.parametrize('state', ['pending', 'callback', 'outstanding', 'frozen'])
def test_unstable_or_undrained_inputs_rejected(tmp_path, monkeypatch, state):
    _, transition = prepare(tmp_path, monkeypatch)
    if state == 'frozen':
        def undrained(*args):
            raise ValueError('previous runtime must drain frozen event')
        monkeypatch.setattr(migration, 'require_drained', undrained)
    else:
        method = {'pending': 'pending', 'callback': 'activation_callback',
                  'outstanding': 'outstanding'}[state]
        monkeypatch.setattr(migration.DeploymentStore, method, lambda *args: {'unfinished': True})
    with pytest.raises(ValueError, match='stable|drain frozen'):
        migration.migrate(tmp_path, 'python', transition, previous_source='previous', check_only=True)


@pytest.mark.parametrize('kind', ['equity_margin', 'futures_margin'])
def test_original_sleeves_cannot_gain_margin_authorization(tmp_path, monkeypatch, kind):
    _, transition = prepare(tmp_path, monkeypatch)
    from factorlab.trading.storage import dumps
    with sqlite3.connect(tmp_path / 'portfolio.sqlite3') as db:
        db.execute('INSERT INTO portfolio_risk_config VALUES(?)',
                   (dumps({'limits': {kind: {next(iter(migration.PACKAGES)): {}}}}),))
    with pytest.raises(ValueError, match='cash-only'):
        migration.migrate(tmp_path, 'python', transition, previous_source='previous', check_only=True)
