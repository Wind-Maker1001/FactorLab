"""Opaque frozen producers cannot rewrite records during position-preserving refresh."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

import pytest

from factorlab.strategies.frozen_artifact import (
    artifact_digest, extract_artifact, validate_frozen_model, verify_frozen_refresh,
)
from factorlab.strategies.package import (
    digest, verify_packaged_model_artifact, verify_artifact_refresh_packages,
)


def artifact():
    value = dict(kind='frozen_model', schema_version=1,
                 compatibility=dict(feature_names=['signal'], symbols=['SYNTH'], producer='fixture-v1'),
                 records={'2026-01': {'coefficient': 0.25}},
                 covered_start='2026-01-01', covered_end='2026-01-31')
    value['artifact_sha256'] = artifact_digest(value)
    return value


def package(value):
    source = 'import json\nMODEL_ARTIFACT = json.loads(' + repr(json.dumps(value)) + ')\n'
    manifest = dict(schema_version=2, interface='FACTORLAB_DECISION_V2',
                    strategy_id='synthetic-model', strategy_version='1', market='ALPACA_US_EQUITY',
                    account_id='paper', symbols=['SYNTH'], execution_mode='target_weights',
                    code_commit='a' * 40, entrypoint='strategy:build', dependencies=[],
                    configuration={}, evidence={'synthetic': True}, migration='artifact_refresh',
                    requirements=dict(data=dict(data_types=['closed_bar'], history_limit=10,
                                                historical_observations=False),
                                      schedule=dict(kind='interval', interval_seconds=60),
                                      state=dict(version='1', migration='preserve', from_versions=[]),
                                      capital=dict(currency='USD', requested='1000'),
                                      execution=dict(order_types=['MARKET'], time_in_force=['DAY'],
                                                     shorting=False, fractional_quantities=False, reduce_only=False)),
                    files={'strategy.py': sha256(b'def build(): pass\n').hexdigest(),
                           'model_artifact.py': sha256(source.encode()).hexdigest()},
                    model_artifact=dict(kind=value['kind'], schema_version=1, file='model_artifact.py',
                                        artifact_sha256=value['artifact_sha256'],
                                        covered_start=value['covered_start'], covered_end=value['covered_end']))
    manifest['package_id'] = digest(manifest)
    return manifest, {'strategy.py': 'def build(): pass\n', 'model_artifact.py': source}


def test_package_append_and_rollback():
    previous = artifact()
    following = deepcopy(previous)
    following['records']['2026-02'] = {'coefficient': 0.5}
    following['covered_end'] = '2026-02-28'
    following['artifact_sha256'] = artifact_digest(following)
    old_manifest, old_sources = package(previous)
    new_manifest, new_sources = package(following)
    assert verify_packaged_model_artifact(new_manifest, new_sources) == following
    verify_artifact_refresh_packages(old_manifest, new_manifest, old_sources=old_sources, new_sources=new_sources)
    verify_artifact_refresh_packages(new_manifest, old_manifest, old_sources=new_sources,
                                    new_sources=old_sources, direction='rollback')


@pytest.mark.parametrize('change', ['record', 'compatibility', 'drop', 'coverage'])
def test_refresh_rejects_runtime_changes(change):
    previous = artifact()
    following = deepcopy(previous)
    if change == 'record':
        following['records']['2026-01']['coefficient'] = 10
    elif change == 'compatibility':
        following['compatibility']['symbols'] = ['OTHER']
    elif change == 'drop':
        following['records'].clear()
    else:
        following['covered_end'] = '2026-01-30'
    following['artifact_sha256'] = artifact_digest(following)
    with pytest.raises(ValueError):
        verify_frozen_refresh(previous, following)


def test_digest_and_zero_execution():
    value = artifact()
    value['records']['2026-01']['coefficient'] = 9
    with pytest.raises(ValueError, match='digest'):
        validate_frozen_model(value)
    with pytest.raises(ValueError, match='only import json'):
        extract_artifact('import os\nMODEL_ARTIFACT = json.loads("{}")')
    with pytest.raises(ValueError, match='only import json and artifact assignment'):
        extract_artifact('import json\nMODEL_ARTIFACT = json.loads("{}")\nraise RuntimeError()')


def test_package_verifier_needs_only_standard_library():
    source = str(Path(__file__).resolve().parents[2] / 'src')
    manifest, sources = package(artifact())
    code = (f'import sys; sys.path.insert(0, {source!r}); '
            'from factorlab.strategies.package import verify_packaged_model_artifact; '
            f'verify_packaged_model_artifact({manifest!r}, {sources!r}); '
            "assert not {'numpy', 'pandas', 'sklearn', 'factorlab.strategies.qlib_blend_ridge'} & set(sys.modules)")
    subprocess.run([sys.executable, '-I', '-S', '-c', code], check=True)
