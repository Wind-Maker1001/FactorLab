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


def test_named_transition_maps_remain_independent(monkeypatch):
    old, new = financial.proofs(next(iter(financial.ENDPOINTS)))
    pins = deepcopy(migration._P18_ALPACA_ENDPOINTS)
    pins[old['manifest']['package_id']][1]['sources'] = 'different-production-endpoint'
    monkeypatch.setattr(migration, '_P17_05_ALPACA_ENDPOINTS', pins)
    migration._require_transition(old, new, old['manifest'], migration.P18_ALPACA_FINANCIAL_TRANSITION)
    with pytest.raises(ValueError, match='endpoint'):
        migration._require_transition(old, new, old['manifest'], QUALIFICATION)
