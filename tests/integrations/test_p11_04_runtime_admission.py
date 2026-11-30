import json

import pytest

from tools import migrate_p11_01_runtime as migration
from tests.integrations.test_p11_01_review_fix_admission import probes


@pytest.mark.parametrize('package', migration.REVIEW_FIX_PACKAGES.values())
@pytest.mark.parametrize('compute', [False, True])
def test_exact_calendar_transition_preserves_import_closure(package, compute):
    transition = json.loads(migration.RUNTIME_STABILITY_TRANSITION_FILE.read_text())
    closure = set(migration.RUNTIME_STABILITY_COMPUTE) if compute else set()
    result = migration.qualify(*probes(transition, package), closure, closure,
                               transition, runtime_stability=True)
    assert result['kind'] == 'P11_04_RUNTIME_STABILITY_TRANSITION'


def test_receipt_storage_is_the_only_permitted_closure_addition():
    transition = json.loads(migration.RUNTIME_STABILITY_TRANSITION_FILE.read_text())
    previous, replacement, manifest = probes(transition, migration.PACKAGES['V69_CAUSAL'])
    old_closure = set(migration.RUNTIME_STABILITY_COMPUTE) - {'factorlab._filesystem'}
    new_closure = old_closure | {'factorlab._filesystem'}
    result = migration.qualify(previous, replacement, manifest, old_closure, new_closure,
                               transition, runtime_stability=True)
    assert result['kind'] == 'P11_04_RUNTIME_STABILITY_TRANSITION'
    for extra in migration.RUNTIME_STABILITY_HOST:
        with pytest.raises(ValueError, match='compute closure'):
            migration.qualify(previous, replacement, manifest, old_closure, new_closure | {extra},
                              transition, runtime_stability=True)


@pytest.mark.parametrize('module', sorted(migration.RUNTIME_STABILITY_COMPUTE | migration.RUNTIME_STABILITY_HOST))
def test_each_continuation_endpoint_rejects_unqualified_source(module):
    transition = json.loads(migration.RUNTIME_STABILITY_TRANSITION_FILE.read_text())
    previous, replacement, manifest = probes(transition, migration.PACKAGES['V69_CAUSAL'])
    replacement['sources'][module] = 'unreviewed'
    closure = set(migration.RUNTIME_STABILITY_COMPUTE)
    with pytest.raises(ValueError, match='exact source pair'):
        migration.qualify(previous, replacement, manifest, closure, closure,
                          transition, runtime_stability=True)


@pytest.mark.parametrize('defect', ['endpoint', 'dependency', 'new_import', 'removed_import', 'reverse'])
def test_calendar_transition_rejects_unqualified_changes(defect):
    transition = json.loads(migration.RUNTIME_STABILITY_TRANSITION_FILE.read_text())
    previous, replacement, manifest = probes(transition, migration.PACKAGES['V69_CAUSAL'])
    old_closure = set(migration.RUNTIME_STABILITY_COMPUTE)
    new_closure = old_closure.copy()
    if defect == 'endpoint':
        replacement['sources']['factorlab.cross_market.calendar'] = 'unreviewed'
    elif defect == 'dependency':
        replacement['dependencies']['numpy'] = 'changed'
    elif defect == 'new_import':
        new_closure.add('factorlab.trading.capital')
    elif defect == 'removed_import':
        new_closure.remove('factorlab.cross_market.calendar')
    else:
        previous, replacement = replacement, previous
    with pytest.raises(ValueError):
        migration.qualify(previous, replacement, manifest, old_closure, new_closure,
                          transition, runtime_stability=True)
