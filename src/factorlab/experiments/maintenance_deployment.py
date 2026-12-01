"""Artifact maintenance handed to the existing instance deployment owner."""
from pathlib import Path

from factorlab.strategies.package import (
    load_package_sources,
    model_refresh_candidate,
    verify_artifact_refresh_packages,
)

from .maintenance import NotReady, Work


class ArtifactRefreshHandler:
    """Consume a published package receipt; never create a deployment controller.

    ``store_factory(instance_id)`` opens an owned store connection. ``package_path``
    resolves installed package IDs. Optional ``controller_step(instance_id)`` calls
    the host's existing deployment owner, rather than constructing another owner.
    Node parameters select ``dependency``, ``instance_id`` and ``expected_active``.
    """

    def __init__(self, store_factory, *, package_path, controller_step=None):
        self.store_factory = store_factory
        self.package_path = package_path
        self.controller_step = controller_step

    def prepare(self, context):
        parameters = context['node']['parameters']
        instance = parameters['instance_id']
        baseline = parameters['expected_active']
        target_path = Path(context['dependencies'][parameters['dependency']]['package_path']).resolve()
        old, old_sources = load_package_sources(self.package_path(baseline))
        new, new_sources = load_package_sources(target_path)
        if old['package_id'] != baseline:
            raise ValueError('Maintenance baseline package identity mismatch')
        verify_artifact_refresh_packages(old, new, old_sources=old_sources, new_sources=new_sources)
        store = self.store_factory(instance)
        try:
            candidate = model_refresh_candidate(store.binding(), new,
                expected_active=baseline, selection_id='maintenance-prepare')
        finally:
            store.close()
        return Work(
            inputs=dict(expected_active=baseline, package_id=new['package_id']),
            parameters=dict(instance_id=instance, mode='hot'),
            payload=dict(package_path=str(target_path), candidate=candidate),
        )

    def _result(self, store, work, operation):
        row = store._rows('switches', 'selection=?', (operation,)).fetchone()
        if row is None:
            return None
        switch = dict(row)
        target = work.inputs['package_id']
        if switch['old'] != work.inputs['expected_active']:
            raise ValueError('Maintenance deployment baseline conflict')
        state = store.snapshot()
        if switch['phase'] == 'SUCCEEDED' and switch['new'] == target:
            if state['active'] != target:
                raise ValueError(f"Maintenance deployment superseded; active={state['active']}")
            return dict(status='ACTIVATED', instance_id=work.parameters['instance_id'],
                        selection_id=operation, switch_id=switch['id'], package_id=target,
                        active=state['active'])
        if switch['phase'] in {'FAILED', 'ROLLED_BACK'}:
            raise ValueError(f"Maintenance deployment {switch['phase']}: {switch['reason']}; active={state['active']}")
        raise NotReady(f"Deployment switch {switch['id']} is {switch['phase']}; active={state['active']}")

    def recover(self, work, directory, operation):
        store = self.store_factory(work.parameters['instance_id'])
        try:
            try:
                return self._result(store, work, operation)
            except NotReady:
                if self.controller_step is None:
                    raise
        finally:
            store.close()
        self.controller_step(work.parameters['instance_id'])
        store = self.store_factory(work.parameters['instance_id'])
        try:
            return self._result(store, work, operation)
        finally:
            store.close()

    def execute(self, work, directory, operation):
        instance = work.parameters['instance_id']
        store = self.store_factory(instance)
        try:
            manifest, sources = load_package_sources(work.payload['package_path'])
            old, old_sources = load_package_sources(self.package_path(work.inputs['expected_active']))
            if manifest['package_id'] != work.inputs['package_id'] or old['package_id'] != work.inputs['expected_active']:
                raise ValueError('Maintenance package identity changed')
            verify_artifact_refresh_packages(old, manifest, old_sources=old_sources, new_sources=sources)
            candidate = dict(work.payload['candidate'], selection_id=operation)
            previous = store._rows('switches', 'selection=?', (operation,)).fetchone()
            if previous is None:
                state = store.snapshot()
                if store.pending() is not None or store.activation_callback() is not None:
                    raise NotReady('Deployment owner is completing another switch')
                if state['active'] is not None and store.outstanding(state['active']):
                    raise NotReady('Deployment owner has outstanding decisions')
            store.request(manifest, candidate, mode='hot')
        finally:
            store.close()
        return self.recover(work, directory, operation)
