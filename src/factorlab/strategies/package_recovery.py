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


def lifecycle_recovery_verifier(old_path, new_path, previous_binding):
    """Bind the lifecycle repair to the already qualified executor identity."""
    return _recovery_verifier(old_path, new_path, previous_binding, qualify_lifecycle_checkpoint_repair)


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
        if ({k: v for k, v in expected_binding.items() if k not in changed}
                != {k: v for k, v in runtime_binding.items() if k not in changed}):
            raise ValueError('lifecycle recovery changes executor identity')
        if (previous_binding['package_id'] != old['package_id']
                or runtime_binding['package_id'] != new['package_id']
                or runtime_binding['code_commit'] != new['code_commit']
                or (previous_binding['code_sha256'], runtime_binding['code_sha256']) != code_hashes):
            raise ValueError('lifecycle recovery runtime package mismatch')

    return qualification, verify
