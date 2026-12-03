from copy import deepcopy

import pytest

from tools.migrate_p16_04_runtime import (
    HOST_FLEET_PACKAGES,
    HOST_LIFECYCLE_SOURCE_PAIRS,
    HOST_RECOVERY_SOURCE_PAIRS,
    qualify,
)


@pytest.mark.parametrize('stage,pairs', [
    ('host-fleet', HOST_RECOVERY_SOURCE_PAIRS),
    ('host-lifecycle', HOST_LIFECYCLE_SOURCE_PAIRS),
])
@pytest.mark.parametrize('package', HOST_FLEET_PACKAGES.values())
def test_exact_host_transition_policy(package, stage, pairs, monkeypatch):
    # Manifest validation is exercised by the saved real-package qualification probe.
    # Here isolate the transition policy using package IDs from the fixed fleet.
    monkeypatch.setattr('factorlab.strategies.package.validate_manifest', lambda manifest: manifest)
    manifest = dict(package_id=package, dependencies=['numpy==2.3.4', 'pandas==2.3.3'],
                    requirements=dict(data=dict(data_types=['closed_bar', 'funding_settlement'])))
    previous = dict(manifest=manifest, binding=dict(package_id=package, runtime_sha256='previous'),
                    sources={name: pair[0] for name, pair in pairs.items() if pair[0] is not None},
                    dependencies={'numpy': 'unchanged'}, interpreter={'python': 'unchanged'})
    candidate = deepcopy(previous)
    candidate['sources'].update({name: pair[1] for name, pair in pairs.items()})
    candidate['binding']['runtime_sha256'] = 'candidate'
    proof = dict(previous=previous, candidate=candidate,
                 previous_closure=['factorlab.strategies.loader'],
                 candidate_closure=['factorlab.strategies.loader'])
    closure = set(proof['previous_closure'])
    qualify(previous, candidate, manifest, closure, closure, stage=stage)
    for name in pairs:
        for side in ('previous', 'candidate'):
            changed = deepcopy(proof)
            changed[side]['sources'][name] = 'unqualified'
            with pytest.raises(ValueError):
                qualify(changed['previous'], changed['candidate'], manifest, closure, closure, stage=stage)
        with pytest.raises(ValueError, match='outside exact package compute closures'):
            qualify(previous, candidate, manifest, closure | {name}, closure | {name}, stage=stage)
    extra = deepcopy(candidate)
    extra['sources']['factorlab.unqualified'] = 'unqualified'
    with pytest.raises(ValueError, match='exact Funding Carry source population'):
        qualify(previous, extra, manifest, closure, closure, stage=stage)
    other_stage = 'host-fleet' if stage == 'host-lifecycle' else 'host-lifecycle'
    with pytest.raises(ValueError, match='exact Funding Carry source population'):
        qualify(previous, candidate, manifest, set(proof['previous_closure']),
                set(proof['candidate_closure']), stage=other_stage)
