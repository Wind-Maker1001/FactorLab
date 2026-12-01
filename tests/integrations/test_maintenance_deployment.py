"""Durable maintenance handoff to instance-scoped deployment switches."""
from contextlib import closing

import pytest

from factorlab.experiments.maintenance import NotReady
from factorlab.experiments.maintenance_deployment import ArtifactRefreshHandler
from factorlab.strategies.deployment import DeploymentStore, DeploymentController, OfflineAdapter
from factorlab.strategies.loader import LoadedStrategy
from test_strategy_management_v2 import package, binding, candidate


@pytest.fixture
def handoff(tmp_path, monkeypatch):
    old, old_release = package(tmp_path, version='1')
    manifest, release = package(tmp_path)
    path = tmp_path / 'deployment.db'
    with closing(DeploymentStore(path)) as store:
        store.register_instance(binding('one'))
        store.register_instance(binding('two'))
    factory = lambda instance: DeploymentStore(path, instance_id=instance)
    with closing(factory('one')) as store, closing(LoadedStrategy.from_strategy_package(old_release, trusted=True)) as strategy:
        store.request(old, candidate(old, 'one', selection='baseline'))
        DeploymentController(store, OfflineAdapter(), load_strategy=lambda _: strategy).step()
    # Exercise the handoff with the small protocol package; artifact verification
    # itself is exercised by the package acceptance suite.
    import factorlab.experiments.maintenance_deployment as module
    monkeypatch.setattr(module, 'verify_artifact_refresh_packages', lambda *args, **kwargs: None)
    monkeypatch.setattr(module, 'model_refresh_candidate',
        lambda bound, target, **kwargs: candidate(target, bound['instance_id'],
            expected=kwargs['expected_active'], selection=kwargs['selection_id']))
    # prepare verifies the configured baseline's content identity, independently
    # of the instance's mutable deployment state.
    handler = ArtifactRefreshHandler(factory, package_path=lambda _: old_release)
    context = dict(node=dict(parameters=dict(dependency='publish', instance_id='one',
        expected_active=old['package_id'])), dependencies={'publish': {'package_path': str(release)}})
    work = handler.prepare(context)
    return handler, work, factory, manifest, release


def test_restart_after_request_and_activation_recovers_receipt(handoff, tmp_path):
    handler, work, factory, manifest, release = handoff
    with pytest.raises(NotReady, match='REQUESTED'):
        handler.execute(work, tmp_path, 'durable-operation')
    with pytest.raises(NotReady):
        handler.recover(work, tmp_path, 'durable-operation')
    with closing(factory('one')) as store, closing(LoadedStrategy.from_strategy_package(release, trusted=True)) as strategy:
        controller = DeploymentController(store, OfflineAdapter(), load_strategy=lambda _: strategy)
        assert controller.step()['active'] == manifest['package_id']
    restarted = ArtifactRefreshHandler(factory, package_path=handler.package_path)
    repeated = restarted.prepare(dict(node=dict(parameters=dict(dependency='publish',
        instance_id='one', expected_active=work.inputs['expected_active'])),
        dependencies={'publish': {'package_path': str(release)}}))
    assert repeated == work
    receipt = restarted.recover(work, tmp_path, 'durable-operation')
    assert receipt['status'] == 'ACTIVATED'
    assert receipt['active'] == manifest['package_id']
    assert restarted.execute(work, tmp_path, 'durable-operation') == receipt
    with closing(factory('one')) as one, closing(factory('two')) as two:
        assert len(one._rows('switches').fetchall()) == 2
        assert two.snapshot()['active'] is None
        assert two.snapshot()['switch'] is None
        with one.atomic():
            one._update('deployment', dict(active=work.inputs['expected_active']))
    with pytest.raises(ValueError, match='superseded'):
        restarted.recover(work, tmp_path, 'durable-operation')


def test_pending_owner_callback_and_failed_switch(handoff, tmp_path):
    handler, work, factory, manifest, release = handoff
    assert handler.recover(work, tmp_path, 'operation') is None
    with pytest.raises(NotReady):
        handler.execute(work, tmp_path, 'operation')
    calls = []
    handler.controller_step = calls.append
    with pytest.raises(NotReady):
        handler.recover(work, tmp_path, 'operation')
    assert calls == ['one']
    with closing(factory('one')) as store:
        store.transition(store.pending(), 'FAILED', reason='rejected')
    with pytest.raises(ValueError, match='FAILED.*rejected'):
        handler.recover(work, tmp_path, 'operation')
