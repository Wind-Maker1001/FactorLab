"""Submission cannot authorize code; the operator's release root is independent."""
from copy import deepcopy
import json

import pytest

from factorlab.experiments.research_tasks import validate_manifest
from factorlab.experiments.strategy_package_workloads import TRUST_ROOT_ENV, trusted_release


def submission():
    return dict(schema_version=1, commit='a' * 40, timeout_seconds=120, budget_cu=0,
        tasks=[dict(id='external', entry='strategy_package_replay', parameters={},
            inputs={name: name + '.json' for name in
                    ('definition', 'bars', 'calendar', 'securities', 'fees', 'actions')},
            device='cpu', memory_budget_mb=1024, gpu_memory_limit_mb=None,
            timeout_seconds=60, outputs=['definition.json', 'study.json'])])


def test_package_submission_cannot_upload_code_or_authorize_itself():
    manifest = submission()
    validate_manifest(manifest)
    for parameters in ({'trusted': True}, {'release_root': '/tmp/releases'}, {'entrypoint': 'mine:Strategy'}):
        altered = deepcopy(manifest)
        altered['tasks'][0]['parameters'] = parameters
        with pytest.raises(ValueError, match='parameters'):
            validate_manifest(altered)
    altered = deepcopy(manifest)
    altered['tasks'][0]['inputs']['code'] = 'strategy.py'
    with pytest.raises(ValueError, match='explicit market tables'):
        validate_manifest(altered)
    for device in ('local_gpu', 'colab'):
        altered = deepcopy(manifest)
        altered['tasks'][0]['device'] = device
        with pytest.raises(ValueError, match='CPU-only'):
            validate_manifest(altered)


def test_missing_operator_trust_never_resolves_uploaded_package(tmp_path, monkeypatch):
    monkeypatch.delenv(TRUST_ROOT_ENV, raising=False)
    (tmp_path / ('b' * 64)).mkdir()
    with pytest.raises(ValueError, match='operator-approved'):
        trusted_release('b' * 64)
    for name in ('../outside', '/absolute', 'b' * 63, 'B' * 64):
        with pytest.raises(ValueError, match='package_id'):
            trusted_release(name)


def test_changed_or_nonpackage_release_is_not_accepted(tmp_path, monkeypatch):
    monkeypatch.setenv(TRUST_ROOT_ENV, str(tmp_path))
    release = tmp_path / ('b' * 64)
    release.mkdir()
    (release / 'manifest.json').write_text(json.dumps({'trusted': True}))
    with pytest.raises(ValueError):
        trusted_release('b' * 64)
