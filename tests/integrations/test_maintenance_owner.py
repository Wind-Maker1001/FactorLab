"""Offline one-shot owner handoff and strict SSH transport contracts."""
from contextlib import closing
from hashlib import sha256
import json

import pytest

from factorlab.experiments.maintenance import NotReady, Retryable
from factorlab.experiments.maintenance_owner import RemoteRefreshHandler, SSHOwner, owner_request
from factorlab.strategies.deployment import DeploymentController, OfflineAdapter
from factorlab.strategies.loader import LoadedStrategy
from test_maintenance_deployment import handoff


def test_remote_handler_freezes_snapshot_and_recovers(handoff, tmp_path, monkeypatch):
    local, _, factory, manifest, release = handoff
    archive = tmp_path / 'published.zip'
    archive.write_bytes(b'archive fixture')
    baseline = local.package_path(None)
    from factorlab.strategies.package import load_package
    old = load_package(baseline)
    import factorlab.experiments.maintenance_owner as module
    monkeypatch.setattr(module, 'install_package', lambda *args: (release, manifest))
    monkeypatch.setattr(module, 'verify_artifact_refresh_packages', lambda *args, **kwargs: None)
    monkeypatch.setattr(module, 'model_refresh_candidate',
        lambda bound, target, **kwargs: dict(schema='FACTORLAB_CHAMPION_PROMOTION_V2',
            binding=bound, selection_id=kwargs['selection_id'], decision='PROMOTE',
            qualified=True, strictly_better=True, expected_active=kwargs['expected_active'],
            package_id=target['package_id'], evidence=target['evidence']))
    with closing(factory('one')) as store:
        database = str(store.path)
    configuration = dict(database=database, releases=str(release.parent), ssh_host='owner')

    class Transport:
        def __init__(self):
            self.calls = []
            self.uploads = []

        def upload(self, path, digest):
            self.uploads.append((path, digest))
            return str(path)

        def __call__(self, action, message):
            self.calls.append(action)
            return owner_request(action, message)

    transport = Transport()
    handler = RemoteRefreshHandler(configuration, transport=transport)
    work = handler.prepare(dict(node=dict(parameters=dict(dependency='publish', instance_id='one')),
        dependencies={'publish': {'archive_path': str(archive)}}))
    assert work.inputs['expected_active'] == old['package_id']
    assert handler.recover(work, tmp_path, 'stable') is None
    with pytest.raises(NotReady):
        handler.execute(work, tmp_path, 'stable')
    with pytest.raises(NotReady):
        handler.recover(work, tmp_path, 'stable')
    with closing(factory('one')) as store, closing(LoadedStrategy.from_strategy_package(release, trusted=True)) as strategy:
        DeploymentController(store, OfflineAdapter(), load_strategy=lambda _: strategy).step()
    restarted = RemoteRefreshHandler(configuration, transport=transport)
    result = restarted.recover(work, tmp_path, 'stable')
    assert result['status'] == 'ACTIVATED'
    assert result['active'] == manifest['package_id']
    assert restarted.execute(work, tmp_path, 'stable') == result
    assert transport.calls.count('snapshot') == 1
    with closing(factory('two')) as other:
        assert other.snapshot()['active'] is None
    archive.write_bytes(b'changed')
    with pytest.raises(ValueError, match='changed'):
        handler.execute(work, tmp_path, 'stable')


def test_strict_ssh_uses_json_stdin_and_standalone_helper(monkeypatch, tmp_path):
    import subprocess
    from types import SimpleNamespace
    calls = []

    def run(arguments, **kwargs):
        calls.append((arguments, kwargs))
        return SimpleNamespace(stdout=json.dumps(dict(status='ABSENT')))

    monkeypatch.setattr(subprocess, 'run', run)
    owner = SSHOwner(dict(ssh_host='user@owner.example', ssh_identity='identity',
        ssh_known_hosts='known_hosts', python='/venv/bin/python', helper_path='/opt/maintenance_owner.py',
        releases='/srv/releases', upload_root='/home/azureuser/maintenance-upload',
        run_as='factorlab-alpaca'))
    payload = dict(operation="untrusted '; shell", instance_id='one')
    assert owner('status', payload) == {'status': 'ABSENT'}
    arguments, kwargs = calls[-1]
    assert 'StrictHostKeyChecking=yes' in arguments
    assert 'BatchMode=yes' in arguments
    assert 'UserKnownHostsFile=known_hosts' in arguments
    assert json.loads(kwargs['input']) == payload
    assert 'untrusted' not in arguments[-1]
    assert '/opt/maintenance_owner.py' in arguments[-1]
    assert arguments[-1].startswith('sudo -n -u factorlab-alpaca -- /venv/bin/python')
    archive = tmp_path / 'package.zip'
    archive.write_bytes(b'archive')
    digest = sha256(b'archive').hexdigest()
    destination = '/home/azureuser/maintenance-upload/maintenance-' + digest + '.zip'
    assert owner.upload(archive, digest) == destination
    assert calls[-3][0][-1] == 'mkdir -p -m 755 /home/azureuser/maintenance-upload'
    assert calls[-2][0][0] == 'scp'
    assert calls[-2][0][-1] == 'user@owner.example:' + destination
    assert calls[-1][0][-1] == 'chmod 644 ' + destination
    assert all('sudo' not in call[0][-1] for call in calls[-3:])
    monkeypatch.setattr(subprocess, 'run', lambda *args, **kwargs: (_ for _ in ()).throw(OSError('offline')))
    with pytest.raises(Retryable):
        owner('status', payload)
