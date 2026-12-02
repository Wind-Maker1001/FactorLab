"""One-shot SSH handoff to an installed deployment owner; never runs training.

The remote environment needs the existing package/deployment APIs and either
this installed module or a standalone copy selected by ``helper_path``.
The existing runtime service remains the sole deployment controller.
"""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import re
import shlex
import subprocess
import sys

from factorlab.strategies.deployment import DeploymentStore
from factorlab.strategies.package import (
    install_package, load_package_sources, model_refresh_candidate,
    verify_artifact_refresh_packages,
)


def owner_request(action, message):
    """Request/status against an instance's actual deployment database."""
    instance = message['instance_id']
    operation = message.get('operation')
    with closing(DeploymentStore(message['database'], instance_id=instance)) as store:
        if action == 'snapshot':
            return dict(status='SNAPSHOT', active=store.snapshot()['active'])
        row = store._rows('switches', 'selection=?', (operation,)).fetchone()
        if action == 'request' and row is None:
            archive = Path(message['archive_path'])
            if sha256(archive.read_bytes()).hexdigest() != message['archive_sha256']:
                raise ValueError('Transferred maintenance archive identity mismatch')
            release, manifest = install_package(archive, message['releases'])
            baseline = message['expected_active']
            old, old_sources = load_package_sources(Path(message['releases']) / baseline)
            new, new_sources = load_package_sources(release)
            if old['package_id'] != baseline:
                raise ValueError('Maintenance baseline identity mismatch')
            verify_artifact_refresh_packages(old, new, old_sources=old_sources, new_sources=new_sources)
            state = store.snapshot()
            if store.pending() is not None or store.activation_callback() is not None:
                return dict(status='PENDING', reason='Deployment owner is completing another switch')
            if state['active'] is not None and store.outstanding(state['active']):
                return dict(status='PENDING', reason='Deployment owner has outstanding decisions')
            candidate = model_refresh_candidate(store.binding(), manifest,
                expected_active=baseline, selection_id=operation)
            store.request(manifest, candidate, mode='hot')
            row = store._rows('switches', 'selection=?', (operation,)).fetchone()
        if row is None:
            return dict(status='ABSENT')
        state = store.snapshot()
        switch = dict(row)
        if switch['old'] != message['expected_active']:
            raise ValueError('Maintenance selection baseline conflict')
        receipt = dict(instance_id=instance, selection_id=operation, switch_id=switch['id'],
                       package_id=switch['new'], active=state['active'], phase=switch['phase'])
        if switch['phase'] == 'SUCCEEDED':
            if state['active'] != switch['new']:
                raise ValueError('Maintenance activation has been superseded')
            return dict(receipt, status='ACTIVATED')
        if switch['phase'] in {'ROLLED_BACK', 'FAILED'}:
            raise ValueError(f"Maintenance switch {switch['phase']}: {switch['reason']}; active={state['active']}")
        return dict(receipt, status='PENDING')


class SSHOwner:
    """Strict known-host SSH transport using JSON stdin, not shell-interpolated payloads."""
    def __init__(self, configuration):
        self.configuration = configuration
        self.host = configuration['ssh_host']
        if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.@-]*', self.host):
            raise ValueError('SSH owner must be a hostname or user@hostname')
        self.options = ['-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
                        '-o', 'ClearAllForwardings=yes', '-o', 'ConnectTimeout=15']
        if configuration.get('ssh_identity'):
            self.options += ['-i', str(configuration['ssh_identity'])]
        if configuration.get('ssh_known_hosts'):
            self.options += ['-o', 'UserKnownHostsFile=' + str(configuration['ssh_known_hosts'])]

    def _run(self, arguments, *, input=None):
        try:
            return subprocess.run(arguments, input=input, text=True, capture_output=True,
                                  check=True, timeout=300).stdout
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as error:
            from factorlab.experiments.maintenance import Retryable
            raise Retryable(f'SSH maintenance handoff failed: {error}') from error

    def upload(self, archive, digest):
        root = PurePosixPath(self.configuration['upload_root'])
        destination = str(root / ('maintenance-' + digest + '.zip'))
        # scp's remote path is interpreted by a remote shell on older clients.
        if not re.fullmatch(r'/[A-Za-z0-9_./-]+', destination):
            raise ValueError('Remote upload_root must be an absolute shell-safe path')
        self._run(['ssh', *self.options, '--', self.host,
                   shlex.join(['mkdir', '-p', '-m', '755', str(root)])])
        self._run(['scp', *self.options, '--', str(archive), self.host + ':' + destination])
        self._run(['ssh', *self.options, '--', self.host,
                   shlex.join(['chmod', '644', destination])])
        return destination

    def __call__(self, action, message):
        python = self.configuration.get('python', 'python')
        helper = self.configuration.get('helper_path')
        command = ([python, helper, action] if helper else
                   [python, '-m', 'factorlab.experiments.maintenance_owner', action])
        if self.configuration.get('run_as'):
            command = ['sudo', '-n', '-u', self.configuration['run_as'], '--', *command]
        output = self._run(['ssh', *self.options, '--', self.host, shlex.join(command)],
                           input=json.dumps(message, allow_nan=False))
        result = json.loads(output)
        if result.get('status') == 'ERROR':
            raise ValueError(result['reason'])
        return result


class RemoteRefreshHandler:
    """Consume archive_path receipts and submit to the existing SSH deployment owner.

    Owner configuration supplies database/releases and SSH transport settings.
    Node parameters supply dependency, instance_id and fixed expected_active.
    An injected transport implements upload(path, digest) and (action, message).
    """
    def __init__(self, configuration, *, transport=None):
        self.configuration = configuration
        self.transport = transport if transport is not None else SSHOwner(configuration)

    def prepare(self, context):
        from factorlab.experiments.maintenance import NotReady, Work
        parameters = context['node']['parameters']
        baseline = parameters.get('expected_active')
        if baseline is None:
            snapshot = self.transport('snapshot', dict(database=self.configuration['database'],
                instance_id=parameters['instance_id']))
            baseline = snapshot['active']
        if baseline is None:
            raise NotReady('Artifact refresh requires an active baseline')
        path = Path(context['dependencies'][parameters['dependency']]['archive_path']).resolve()
        digest = sha256(path.read_bytes()).hexdigest()
        return Work(inputs=dict(archive_sha256=digest, expected_active=baseline),
            parameters=dict(instance_id=parameters['instance_id'], database=self.configuration['database'],
                            releases=self.configuration['releases'], ssh_host=self.configuration.get('ssh_host')),
            payload=dict(archive_path=str(path)))

    def _message(self, work, operation):
        return dict(database=work.parameters['database'], releases=work.parameters['releases'],
                    instance_id=work.parameters['instance_id'], expected_active=work.inputs['expected_active'],
                    operation=operation, archive_sha256=work.inputs['archive_sha256'])

    @staticmethod
    def _receipt(result):
        from factorlab.experiments.maintenance import NotReady
        if result['status'] == 'ABSENT':
            return None
        if result['status'] == 'PENDING':
            raise NotReady(result.get('reason', 'Deployment request pending activation'))
        if result['status'] != 'ACTIVATED':
            raise ValueError('Unknown deployment owner response')
        return result

    def recover(self, work, directory, operation):
        return self._receipt(self.transport('status', self._message(work, operation)))

    def execute(self, work, directory, operation):
        archive = Path(work.payload['archive_path'])
        if sha256(archive.read_bytes()).hexdigest() != work.inputs['archive_sha256']:
            raise ValueError('Published maintenance archive changed')
        message = self._message(work, operation)
        message['archive_path'] = self.transport.upload(archive, work.inputs['archive_sha256'])
        return self._receipt(self.transport('request', message))


def main(argv=None):
    arguments = sys.argv[1:] if argv is None else argv
    if arguments not in [['request'], ['status'], ['snapshot']]:
        raise ValueError('Expected request, status or snapshot')
    message = json.load(sys.stdin)
    try:
        result = owner_request(arguments[0], message)
    except ValueError as error:
        result = dict(status='ERROR', reason=str(error))
    print(json.dumps(result, allow_nan=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
