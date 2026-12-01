from copy import deepcopy
import json

import pytest

from tools import migrate_p11_01_runtime as migration


@pytest.mark.parametrize('mode,transition_file,kind', [
    ('short_fill_recovery', migration.SHORT_FILL_TRANSITION_FILE, 'P16_01_SHORT_FILL_RECOVERY'),
    ('financing_recovery', migration.FINANCING_TRANSITION_FILE, 'P16_01_FINANCING_RECOVERY'),
])
@pytest.mark.parametrize('defect', [None, 'endpoint', 'extra_source', 'compute_import',
                                  'closure', 'dependency', 'package', 'reverse'])
def test_recovery_preserves_unlisted_runtime_contract(mode, transition_file, kind, defect):
    transition = json.loads(transition_file.read_text())
    name, pair = next(iter(transition['source_pairs'].items()))
    manifest = {'package_id': migration.PACKAGES['V69_CAUSAL']}
    previous = dict(manifest=manifest, binding=dict(package_id=manifest['package_id'],
                    runtime_sha256='old'), sources={name: pair['previous']},
                    dependencies={'numpy': 'unchanged'}, interpreter={'stdlib': 'unchanged'})
    replacement = deepcopy(previous)
    replacement['binding']['runtime_sha256'] = 'new'
    replacement['sources'][name] = pair['replacement']
    old_closure, new_closure = set(), set()
    if defect == 'endpoint':
        replacement['sources'][name] = 'other'
    elif defect == 'extra_source':
        transition['source_pairs']['factorlab.trading.capital'] = dict(previous='a', replacement='b')
    elif defect == 'compute_import':
        old_closure.add(name)
        new_closure.add(name)
    elif defect == 'closure':
        new_closure.add('other')
    elif defect == 'dependency':
        replacement['dependencies']['numpy'] = 'changed'
    elif defect == 'package':
        manifest['package_id'] = 'unknown'
    elif defect == 'reverse':
        previous, replacement = replacement, previous
    if defect is None:
        receipt = migration.qualify(previous, replacement, manifest, old_closure, new_closure,
                                    transition, **{mode: True})
        assert receipt['kind'] == kind
    else:
        with pytest.raises(ValueError):
            migration.qualify(previous, replacement, manifest, old_closure, new_closure,
                              transition, **{mode: True})
