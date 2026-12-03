"""Exact, forward-only compatibility qualification for checkpoint consumer repairs."""
from hashlib import sha256
import json

from .package import digest, load_package_sources


LIFECYCLE_PACKAGE = '0876e9c2cc3eb6bf5d54f656c6e4cd8b26102a828ad29340fc7fc1e0e54ef782'
CASH_STATE_SOURCES = (
    'f1f61925e80e95a4cf73aaaf7e79700bf63e4aabcfd094fa6e79924db066e274',
    'c58e5ab24ba427e7e628220e3616592b833a755c161800df3f3d69de2e7cce82',
)


def qualify_lifecycle_checkpoint_repair(old_path, new_path):
    """Verify sources without importing them; return an evidence-bound recovery receipt."""
    old, old_sources = load_package_sources(old_path)
    new, new_sources = load_package_sources(new_path)
    if old['package_id'] != LIFECYCLE_PACKAGE:
        raise ValueError('unsupported lifecycle recovery baseline')
    if (set(old_sources) != {'strategy.py'} or set(new_sources) != {'strategy.py'}
            or tuple(sha256(sources['strategy.py'].encode()).hexdigest()
                     for sources in (old_sources, new_sources)) != CASH_STATE_SOURCES):
        raise ValueError('unsupported lifecycle recovery source pair')
    ignored = {'package_id', 'files', 'code_commit'}
    if ({k: v for k, v in old.items() if k not in ignored}
            != {k: v for k, v in new.items() if k not in ignored}):
        raise ValueError('lifecycle recovery changes package contract')
    evidence = dict(kind='P16_01_LIFECYCLE_JSON_CASH', previous=old['package_id'],
                    replacement=new['package_id'], sources=list(CASH_STATE_SOURCES))
    return dict(evidence, selection_id='checkpoint-recovery:' + digest(evidence))


FUNDING_CARRY_PACKAGE = '819be2118fc6ab5b6a6adc8bf9ebfdd0c17b2a801da6a5a1ddca1804750c8097'
FUNDING_CARRY_SOURCES = (
    '66d2aec1850fbf3f8e3d01457b6722e42725327f4705678cd75341b2f83d8d1f',
    'c75cc05c0e2f5d15e5aa98c8a4d43303adcc1dfd615e9c5449a1fe3b97c99a74',
)


def qualify_funding_carry_missing_turnover(old_path, new_path):
    """Admit the exact missing-value consumer repair with unchanged frozen research."""
    old, old_sources = load_package_sources(old_path)
    new, new_sources = load_package_sources(new_path)
    nullable = old['package_id'] == '1c3f1328a1aff8b16ba3f070f3eff7b1cc5ca2a4496eb01d9d1c84e12393da74'
    if old['package_id'] != FUNDING_CARRY_PACKAGE and not nullable:
        raise ValueError('unsupported funding carry recovery baseline')
    sources = ((FUNDING_CARRY_SOURCES[1],
                '54f9433a5a952d887d33c452c1ea75d610e80444ad5cc08bcb7698350915237f')
               if nullable else FUNDING_CARRY_SOURCES)
    if (set(old_sources) != set(new_sources)
            or tuple(sha256(sources['runtime.py'].encode()).hexdigest()
                     for sources in (old_sources, new_sources)) != sources
            or any(old_sources[name] != new_sources[name] for name in old_sources if name != 'runtime.py')
            or any(old['files'][name] != new['files'][name] for name in old['files'] if name != 'runtime.py')):
        raise ValueError('unsupported funding carry recovery source pair')
    ignored = {'package_id', 'files', 'code_commit', 'requirements'}
    requirements = json.loads(json.dumps(old['requirements']))
    requirements['data']['historical_nullable_bar_fields' if nullable else 'required_bar_fields'] = ['quote_volume']
    if (new['requirements'] != requirements
            or {k: v for k, v in old.items() if k not in ignored}
            != {k: v for k, v in new.items() if k not in ignored}):
        raise ValueError('funding carry recovery changes frozen contract')
    evidence = dict(kind=('P16_04_HISTORICAL_NULL_TURNOVER' if nullable
                          else 'P16_04_MISSING_QUOTE_TURNOVER'), previous=old['package_id'],
                    replacement=new['package_id'], sources=list(sources))
    return dict(evidence, selection_id='checkpoint-recovery:' + digest(evidence))


def lifecycle_recovery_verifier(old_path, new_path, previous_binding):
    """Bind the lifecycle repair to the already qualified executor identity."""
    return _recovery_verifier(old_path, new_path, previous_binding, qualify_lifecycle_checkpoint_repair)


def funding_carry_recovery_verifier(old_path, new_path, previous_binding):
    """Bind the missing-turnover repair to the original executor identity."""
    return _recovery_verifier(old_path, new_path, previous_binding, qualify_funding_carry_missing_turnover)


def _recovery_verifier(old_path, new_path, previous_binding, qualify):
    qualification = qualify(old_path, new_path)
    old, old_sources = load_package_sources(old_path)
    new, new_sources = load_package_sources(new_path)
    code_hashes = tuple(sha256(json.dumps(sources, sort_keys=True).encode()).hexdigest()
                        for sources in (old_sources, new_sources))

    def verify(old_manifest, manifest, binding, runtime_binding, receipt):
        if old_manifest != old or manifest != new or receipt != qualification:
            raise ValueError('lifecycle recovery qualification identity changed')
        if (binding['strategy_id'] != old['strategy_id']
                or binding['account_id'] != old['account_id']):
            raise ValueError('lifecycle recovery binding changed')
        changed = {'package_id', 'code_commit', 'code_sha256'}
        expected_binding = dict(previous_binding)
        if qualification['kind'] in {'P16_04_MISSING_QUOTE_TURNOVER', 'P16_04_HISTORICAL_NULL_TURNOVER'}:
            from copy import deepcopy
            expected_binding['spec'] = deepcopy(previous_binding['spec'])
            field = ('historical_nullable_bar_fields'
                     if qualification['kind'] == 'P16_04_HISTORICAL_NULL_TURNOVER'
                     else 'required_bar_fields')
            expected_binding['spec']['data'][field] = ['quote_volume']
        if ({k: v for k, v in expected_binding.items() if k not in changed}
                != {k: v for k, v in runtime_binding.items() if k not in changed}):
            raise ValueError('lifecycle recovery changes executor identity')
        if (previous_binding['package_id'] != old['package_id']
                or runtime_binding['package_id'] != new['package_id']
                or runtime_binding['code_commit'] != new['code_commit']
                or (previous_binding['code_sha256'], runtime_binding['code_sha256']) != code_hashes):
            raise ValueError('lifecycle recovery runtime package mismatch')

    return qualification, verify
