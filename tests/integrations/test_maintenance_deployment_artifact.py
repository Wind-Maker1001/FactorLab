"""Real frozen Ridge package verification through the generic handoff."""
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path

import pytest

from factorlab.experiments.maintenance_deployment import ArtifactRefreshHandler
from factorlab.strategies.deployment import DeploymentStore
from factorlab.strategies.package import install_package
from factorlab.strategies.qlib_blend_ridge import canonical_artifact_digest
from factorlab.strategies.v179_v182_runtime import build_v179_package


def test_real_installed_refresh_and_historical_rewrite_rejection(tmp_path):
    fixture = Path(__file__).parents[2] / 'examples/v179_v182_alpaca/artifacts/v179_v182_ridge_target.json'
    artifact = json.loads(fixture.read_text(encoding='utf-8'))
    baseline = deepcopy(artifact)
    baseline['models'].pop(max(baseline['models']))
    baseline['covered_end'] = max(baseline['models']) + '-28'
    baseline['artifact_sha256'] = canonical_artifact_digest(baseline)
    releases = {}
    for name, value in [('baseline', baseline), ('target', artifact)]:
        archive = tmp_path / (name + '.zip')
        manifest = build_v179_package(account_id='paper', capital='10000', model_artifact=value,
            code_commit='1' * 40, destination=archive, evidence={'record': name},
            feed='iex', migration='artifact_refresh')
        release, manifest = install_package(archive, tmp_path / 'releases')
        releases[name] = (release, manifest)
    path = tmp_path / 'deployment.db'
    with closing(DeploymentStore(path)) as store:
        store.register_instance(dict(market='ALPACA_US_EQUITY', account_id='paper',
            strategy_id='V179_TREND_BLEND', instance_id='one', allocation_id='one'))
    handler = ArtifactRefreshHandler(lambda instance: DeploymentStore(path, instance_id=instance),
        package_path=lambda _: releases['baseline'][0])
    context = dict(node=dict(parameters=dict(dependency='publish', instance_id='one',
        expected_active=releases['baseline'][1]['package_id'])),
        dependencies={'publish': {'package_path': str(releases['target'][0])}})
    work = handler.prepare(context)
    assert work.inputs['package_id'] == releases['target'][1]['package_id']
    # Changing a historical fitted coefficient violates append-only compatibility.
    changed = deepcopy(artifact)
    model = changed['models'][min(changed['models'])]
    model['ridge_coef'][0] += 1
    changed['artifact_sha256'] = canonical_artifact_digest(changed)
    archive = tmp_path / 'rewritten.zip'
    build_v179_package(account_id='paper', capital='10000', model_artifact=changed,
        code_commit='1' * 40, destination=archive, evidence={'record': 'rewritten'},
        feed='iex', migration='artifact_refresh')
    release, _ = install_package(archive, tmp_path / 'releases')
    context['dependencies']['publish']['package_path'] = str(release)
    with pytest.raises(ValueError):
        handler.prepare(context)
