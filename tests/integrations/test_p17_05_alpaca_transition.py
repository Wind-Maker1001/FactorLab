from copy import deepcopy

import pytest

from factorlab.strategies import runtime_migration as migration
import test_p18_alpaca_financial_transition as financial


QUALIFICATION = migration.P17_05_ALPACA_PRODUCTION_TRANSITION


@pytest.mark.parametrize('qualification', [QUALIFICATION, migration.P17_05_ALPACA_PRODUCTION_ROLLBACK])
def test_unqualified_production_transition_rejects_even_empty_population(monkeypatch, qualification):
    monkeypatch.setattr(migration, '_P17_05_ALPACA_ENDPOINTS', {})
    with pytest.raises(ValueError, match='not qualified'):
        migration._require_population({}, 'alpaca', qualification)


@pytest.fixture(params=[False, True], ids=['forward', 'rollback'])
def qualified(monkeypatch, request):
    monkeypatch.setattr(migration, '_P17_05_ALPACA_ENDPOINTS', deepcopy(migration._P18_ALPACA_ENDPOINTS))
    qualification = QUALIFICATION
    if request.param:
        qualification = migration.P17_05_ALPACA_PRODUCTION_ROLLBACK
        original = financial.proofs
        def reverse_proofs(package_id):
            return list(reversed(original(package_id)))
        monkeypatch.setattr(financial, 'proofs', reverse_proofs)
    monkeypatch.setattr(financial, 'QUALIFICATION', qualification)


@pytest.mark.parametrize('defect', [None, 'endpoint', 'closure', 'dependency', 'population'])
def test_production_preparation(tmp_path, monkeypatch, qualified, defect):
    financial.test_preparation_applies_named_qualification(tmp_path, monkeypatch, defect)


@pytest.mark.parametrize('package_id', financial.ENDPOINTS)
@pytest.mark.parametrize('defect', [None, 'endpoint', 'closure', 'package', 'reverse', 'dependency', 'binding'])
def test_production_exact_endpoints(qualified, package_id, defect):
    financial.test_exact_four_package_financial_endpoints(package_id, defect)


@pytest.mark.parametrize('defect', ['missing', 'extra', 'duplicate', 'market', 'name'])
def test_production_exact_population(qualified, defect):
    financial.test_exact_population_rejects_other_fleets(defect)


@pytest.mark.parametrize('failed_owner', ['one', 'two', 'three', 'four'])
@pytest.mark.parametrize('full', [False, True])
def test_production_atomic_admission(tmp_path, monkeypatch, qualified, failed_owner, full):
    original = financial.four_prepared
    def prepared(*args):
        result = original(*args)
        monkeypatch.setattr(migration, '_P17_05_ALPACA_ENDPOINTS', migration._P18_ALPACA_ENDPOINTS)
        return result
    monkeypatch.setattr(financial, 'four_prepared', prepared)
    financial.test_named_admission_rolls_back_and_retries_without_rewriting_state(
        tmp_path, monkeypatch, failed_owner, full)


def test_sealed_production_population_starts_at_financial_endpoint():
    pins = migration._P17_05_ALPACA_ENDPOINTS
    assert len(pins) == 4
    assert set(pins) == set(migration._P18_ALPACA_ENDPOINTS)
    for package_id, (old, new) in pins.items():
        assert old == migration._P18_ALPACA_ENDPOINTS[package_id][1]
        assert old['compute_closure'] == new['compute_closure']
        assert old['sources'] != new['sources']


def test_rollback_is_exact_inverse_not_forward_alias(monkeypatch):
    pins = deepcopy(migration._P18_ALPACA_ENDPOINTS)
    monkeypatch.setattr(migration, '_P17_05_ALPACA_ENDPOINTS', pins)
    reverse = migration._transition_endpoints(migration.P17_05_ALPACA_PRODUCTION_ROLLBACK)
    for package_id in pins:
        old, new = financial.proofs(package_id)
        assert reverse[package_id] == list(reversed(pins[package_id]))
        migration._require_transition(new, old, old['manifest'], migration.P17_05_ALPACA_PRODUCTION_ROLLBACK)
        with pytest.raises(ValueError, match='endpoint'):
            migration._require_transition(old, new, old['manifest'], migration.P17_05_ALPACA_PRODUCTION_ROLLBACK)
    assert migration._P17_05_ALPACA_ENDPOINTS == pins


@pytest.mark.parametrize('rollback', [False, True])
@pytest.mark.parametrize('defect', [None, 'scipy-version', 'scipy-file', 'extra-dependency',
                                  'existing-dependency', 'interpreter', 'missing-scipy', 'both-scipy',
                                  'endpoint', 'closure', 'binding'])
def test_receipt_scipy_exact_dependency_delta(monkeypatch, rollback, defect):
    package_id = next(iter(financial.ENDPOINTS))
    old, new = financial.proofs(package_id)
    scipy = {'version': '1.17.1', 'files': {'scipy/optimize/_slsqp.so': 'pinned-bytes'}}
    new['dependencies']['scipy'] = deepcopy(scipy)
    monkeypatch.setattr(migration, '_P17_05_SCIPY_IDENTITY', migration.content_identity(scipy))
    endpoints = {package_id: [dict(sources=migration.content_identity(proof['sources']),
                                  compute_closure=migration.content_identity(proof['compute_closure']))
                              for proof in (old, new)]}
    monkeypatch.setattr(migration, '_P17_05_RECEIPT_SCIPY_ENDPOINTS', endpoints)
    if defect == 'scipy-version':
        new['dependencies']['scipy']['version'] = '1.17.2'
    elif defect == 'scipy-file':
        new['dependencies']['scipy']['files']['scipy/optimize/_slsqp.so'] = 'different'
    elif defect == 'extra-dependency':
        new['dependencies']['unreviewed'] = 'added'
    elif defect == 'existing-dependency':
        new['dependencies']['numpy'] = 'different'
    elif defect == 'interpreter':
        new['interpreter']['stdlib'] = 'different'
    elif defect == 'missing-scipy':
        del new['dependencies']['scipy']
    elif defect == 'both-scipy':
        old['dependencies']['scipy'] = deepcopy(scipy)
    elif defect == 'endpoint':
        new['sources']['unreviewed'] = 'different'
    elif defect == 'closure':
        new['compute_closure'].append('unreviewed')
    elif defect == 'binding':
        new['binding']['package_id'] = 'different'
    qualification = (migration.P17_05_RECEIPT_SCIPY_ROLLBACK if rollback
                     else migration.P17_05_RECEIPT_SCIPY_TRANSITION)
    previous, replacement = (new, old) if rollback else (old, new)
    unchanged = deepcopy((previous, replacement))
    if defect is None:
        migration._require_transition(previous, replacement, old['manifest'], qualification)
        with pytest.raises(ValueError):
            migration.require_compatible(previous, replacement, old['manifest'])
    else:
        with pytest.raises(ValueError):
            migration._require_transition(previous, replacement, old['manifest'], qualification)
    assert (previous, replacement) == unchanged


@pytest.mark.parametrize('rollback', [False, True])
@pytest.mark.parametrize('defect', [None, 'endpoint', 'closure', 'dependency', 'population'])
def test_receipt_scipy_preparation_persistence(tmp_path, monkeypatch, rollback, defect):
    original = financial.proofs
    scipy = {'version': '1.17.1', 'files': {'scipy/optimize/_slsqp.so': 'pinned-bytes'}}
    pins = {}
    for package_id in financial.ENDPOINTS:
        pins[package_id] = [dict(sources=migration.content_identity(proof['sources']),
                                 compute_closure=migration.content_identity(proof['compute_closure']))
                            for proof in original(package_id)]
    def proofs(package_id):
        old, new = original(package_id)
        new['dependencies']['scipy'] = deepcopy(scipy)
        return [new, old] if rollback else [old, new]
    monkeypatch.setattr(financial, 'proofs', proofs)
    monkeypatch.setattr(financial, 'QUALIFICATION', migration.P17_05_RECEIPT_SCIPY_ROLLBACK
                        if rollback else migration.P17_05_RECEIPT_SCIPY_TRANSITION)
    monkeypatch.setattr(migration, '_P17_05_RECEIPT_SCIPY_ENDPOINTS', pins)
    monkeypatch.setattr(migration, '_P17_05_SCIPY_IDENTITY', migration.content_identity(scipy))
    import json
    financial.prepared_batch(tmp_path, monkeypatch)
    pairs = {package_id: proofs(package_id) for package_id in financial.ENDPOINTS}
    active = {str(n): dict(package_id=package_id, manifest=pair[0]['manifest'], binding={})
              for n, (package_id, pair) in enumerate(pairs.items())}
    replacement = next(iter(pairs.values()))[1]
    if defect == 'endpoint':
        replacement['sources']['unreviewed'] = 'changed'
    elif defect == 'closure':
        replacement['compute_closure'].append('unreviewed')
    elif defect == 'dependency':
        for pair in pairs.values():
            pair[1]['dependencies']['numpy'] = 'changed'
    elif defect == 'population':
        active.pop('0')
    monkeypatch.setattr(migration, '_active', lambda registry: active)
    monkeypatch.setattr(migration.subprocess, 'check_output', lambda *args, **kwargs:
                        json.dumps([str(tmp_path / 'old-source'), str(tmp_path), str(tmp_path / 'old-python')]))
    def batch(python, *args, **kwargs):
        index = 0 if python == 'old' else 1
        environment = next(iter(pairs.values()))[index]
        return dict(immutable=True, packages=[pair[index] for pair in pairs.values()],
                    dependencies=environment['dependencies'], interpreter=environment['interpreter'],
                    references=[], generation={}, roots=[], environment_roots=[])
    monkeypatch.setattr(migration, 'probe_batch', batch)
    qualification = financial.QUALIFICATION
    if defect is not None:
        with pytest.raises(ValueError):
            migration.prepare(tmp_path, 'old', market='alpaca', qualification=qualification)
        return
    prepared = migration.prepare(tmp_path, 'old', market='alpaca', qualification=qualification)
    restored = migration.read_preparation(tmp_path, prepared['reference_path'], market='alpaca')
    assert restored['qualification'] == qualification
    assert restored['pairs'] == prepared['pairs']
    assert restored['previous']['dependencies'] != restored['replacement']['dependencies']


@pytest.fixture(params=[False, True], ids=['forward', 'rollback'])
def announcement_qualified(monkeypatch, request):
    monkeypatch.setattr(migration, '_P17_05_ANNOUNCEMENT_ENDPOINTS',
                        deepcopy(migration._P18_ALPACA_ENDPOINTS))
    qualification = migration.P17_05_ANNOUNCEMENT_TRANSITION
    if request.param:
        qualification = migration.P17_05_ANNOUNCEMENT_ROLLBACK
        original = financial.proofs
        monkeypatch.setattr(financial, 'proofs', lambda package_id:
                            list(reversed(original(package_id))))
    monkeypatch.setattr(financial, 'QUALIFICATION', qualification)


@pytest.mark.parametrize('defect', [None, 'endpoint', 'closure', 'dependency', 'population'])
def test_announcement_preparation_persistence(tmp_path, monkeypatch, announcement_qualified, defect):
    financial.test_preparation_applies_named_qualification(tmp_path, monkeypatch, defect)


@pytest.mark.parametrize('package_id', financial.ENDPOINTS)
@pytest.mark.parametrize('defect', [None, 'endpoint', 'closure', 'package', 'reverse', 'dependency', 'binding'])
def test_announcement_exact_endpoints(announcement_qualified, package_id, defect):
    financial.test_exact_four_package_financial_endpoints(package_id, defect)


@pytest.mark.parametrize('defect', ['interpreter', 'scipy-removal', 'scipy-change'])
def test_announcement_does_not_inherit_scipy_exemption(announcement_qualified, defect):
    old, new = financial.proofs(next(iter(financial.ENDPOINTS)))
    scipy = {'version': '1.17.1', 'files': {'scipy/optimize/_slsqp.so': 'same'}}
    old['dependencies']['scipy'] = deepcopy(scipy)
    new['dependencies']['scipy'] = deepcopy(scipy)
    if defect == 'interpreter':
        new['interpreter']['stdlib'] = 'changed'
    elif defect == 'scipy-removal':
        del new['dependencies']['scipy']
    else:
        new['dependencies']['scipy']['files']['scipy/optimize/_slsqp.so'] = 'changed'
    with pytest.raises(ValueError, match='unproved runtime compatibility'):
        migration._require_transition(old, new, old['manifest'], financial.QUALIFICATION)


@pytest.mark.parametrize('defect', ['missing', 'extra', 'duplicate', 'market', 'name'])
def test_announcement_exact_population(announcement_qualified, defect):
    financial.test_exact_population_rejects_other_fleets(defect)


def test_named_transition_maps_remain_independent(monkeypatch):
    old, new = financial.proofs(next(iter(financial.ENDPOINTS)))
    pins = deepcopy(migration._P18_ALPACA_ENDPOINTS)
    pins[old['manifest']['package_id']][1]['sources'] = 'different-production-endpoint'
    monkeypatch.setattr(migration, '_P17_05_ALPACA_ENDPOINTS', pins)
    migration._require_transition(old, new, old['manifest'], migration.P18_ALPACA_FINANCIAL_TRANSITION)
    with pytest.raises(ValueError, match='endpoint'):
        migration._require_transition(old, new, old['manifest'], QUALIFICATION)
