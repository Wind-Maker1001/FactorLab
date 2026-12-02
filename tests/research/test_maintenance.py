import json
from threading import Barrier

import pytest

from factorlab.experiments.maintenance import (
    Coordinator, MaintenanceStore, NotReady, Registry, Retryable, Work,
)


def node(name, dependencies=(), handler='snapshot', **parameters):
    return dict(id=name, handler=handler, version='1', depends_on=list(dependencies),
                parameters=parameters, resources=dict(cpu=1, memory_mb=32),
                retry=dict(attempts=2, backoff_seconds=10))


def contract(nodes, **trigger):
    return dict(schema_version=1, id='parameters', version='1', nodes=nodes,
                trigger=dict(kind='interval', start='2026-12-01T00:00:00+00:00',
                             seconds=86400, catchup_limit=12, **trigger))


class Snapshot:
    def __init__(self):
        self.calls = []
        self.ready = True
        self.fail = False
        self.interrupt = False
        self.barrier = None

    def prepare(self, context):
        if not self.ready:
            raise NotReady('Source snapshot not yet available')
        return Work(inputs={'cutoff': context['knowledge_cutoff']},
                    parameters=context['node']['parameters'], payload={})

    def recover(self, work, directory, operation):
        receipt = directory/'receipt.json'
        return json.loads(receipt.read_text()) if receipt.exists() else None

    def execute(self, work, directory, operation):
        self.calls.append(operation)
        if self.barrier:
            self.barrier.wait(timeout=5)
        if self.fail:
            raise Retryable('Temporary source failure')
        receipt = dict(operation=operation, artifact_type='factor_parameters', version=operation)
        (directory/'receipt.json').write_text(json.dumps(receipt))
        if self.interrupt:
            raise KeyboardInterrupt()
        return receipt


def setup(tmp_path, handler=None):
    handler = handler or Snapshot()
    registry = Registry()
    registry.register('snapshot', '1', handler)
    store = MaintenanceStore(tmp_path/'maintenance.sqlite')
    return Coordinator(store, registry, tmp_path/'jobs', cpu=2, memory_mb=64), handler


def test_shared_artifact_dag_and_duplicate_ticks(tmp_path):
    coordinator, handler = setup(tmp_path)
    definition = contract([node('shared-a'), node('shared-b'),
                           node('publish', ['shared-a', 'shared-b'], kind='publish')])
    state = coordinator.tick(definition, now='2026-12-01T01:00:00Z')
    assert len(handler.calls) == 2
    assert len(state['jobs']) == 2
    assert {n['state'] for n in state['nodes']} == {'SUCCEEDED'}
    restarted, _ = setup(tmp_path, handler)
    restarted.tick(definition, now='2026-12-01T02:00:00Z')
    assert len(handler.calls) == 2


def test_data_delay_does_not_spend_retry(tmp_path):
    coordinator, handler = setup(tmp_path)
    handler.ready = False
    definition = contract([node('snapshot')])
    state = coordinator.tick(definition, now='2026-12-01T01:00:00Z')
    assert state['jobs'] == []
    assert state['nodes'][0]['state'] == 'WAITING'
    handler.ready = True
    state = coordinator.tick(definition, now='2026-12-01T02:00:00Z')
    assert state['jobs'][0]['attempts'] == 1
    assert state['nodes'][0]['state'] == 'SUCCEEDED'


def test_retry_backoff_then_resume(tmp_path):
    coordinator, handler = setup(tmp_path)
    definition = contract([node('snapshot')])
    handler.fail = True
    coordinator.tick(definition, now='2026-12-01T01:00:00Z')
    handler.fail = False
    coordinator.tick(definition, now='2026-12-01T01:00:05Z')
    assert len(handler.calls) == 1
    state = coordinator.tick(definition, now='2026-12-01T01:00:11Z')
    assert state['jobs'][0]['attempts'] == 2
    assert state['nodes'][0]['state'] == 'SUCCEEDED'


def test_crash_after_external_receipt_reconciles_without_repeat(tmp_path):
    coordinator, handler = setup(tmp_path)
    definition = contract([node('snapshot')])
    handler.interrupt = True
    with pytest.raises(KeyboardInterrupt):
        coordinator.tick(definition, now='2026-12-01T01:00:00Z')
    handler.interrupt = False
    restarted, _ = setup(tmp_path, handler)
    state = restarted.tick(definition, now='2026-12-01T01:01:00Z')
    assert len(handler.calls) == 1
    assert state['jobs'][0]['attempts'] == 1
    assert state['nodes'][0]['state'] == 'SUCCEEDED'


def test_independent_stages_actually_parallel(tmp_path):
    coordinator, handler = setup(tmp_path)
    handler.barrier = Barrier(2)
    state = coordinator.tick(contract([node('a', value=1), node('b', value=2)]),
                             now='2026-12-01T01:00:00Z')
    assert len(handler.calls) == 2
    assert all(n['state'] == 'SUCCEEDED' for n in state['nodes'])


def test_catchup_and_cross_year(tmp_path):
    coordinator, handler = setup(tmp_path)
    definition = contract([node('snapshot')])
    definition['trigger']['start'] = '2026-12-30T00:00:00Z'
    state = coordinator.tick(definition, now='2027-01-02T00:00:00Z')
    assert len(state['occurrences']) == 4
    assert len(handler.calls) == 4
    coordinator.tick(definition, now='2027-01-02T00:00:00Z')
    assert len(handler.calls) == 4


def test_configuration_update_does_not_duplicate_waiting_period(tmp_path):
    coordinator, handler = setup(tmp_path)
    definition = contract([node('snapshot')])
    handler.ready = False
    coordinator.tick(definition, now='2026-12-01T01:00:00Z')
    definition['configuration'] = {'snapshot_root': 'newly-qualified-inputs'}
    handler.ready = True
    state = coordinator.tick(definition, now='2026-12-01T02:00:00Z')
    assert len(state['occurrences']) == 1
    assert len(handler.calls) == 1


def test_pending_execution_preserves_retry_budget(tmp_path):
    class Pending(Snapshot):
        def execute(self, work, directory, operation):
            raise NotReady('Owner is reconciling open orders')
    coordinator, _ = setup(tmp_path, Pending())
    definition = contract([node('snapshot')])
    state = coordinator.tick(definition, now='2026-12-01T01:00:00Z')
    assert state['jobs'][0]['attempts'] == 0
    assert state['jobs'][0]['state'] == 'WAITING'


def test_effective_deadline_blocks_new_work_but_recovers_completed_work(tmp_path):
    coordinator, handler = setup(tmp_path)
    definition = contract([node('snapshot')])
    definition['trigger'] = dict(kind='event', event='parameters_available',
                                 start='2026-12-01T00:00:00Z')
    event = dict(type='parameters_available', period='revision-42',
                 due_at='2026-12-01T01:00:00Z', knowledge_cutoff='2026-12-01T01:00:00Z',
                 deadline='2026-12-01T02:00:00Z')
    handler.interrupt = True
    with pytest.raises(KeyboardInterrupt):
        coordinator.tick(definition, now='2026-12-01T01:30:00Z', events=[event])
    handler.interrupt = False
    state = coordinator.tick(definition, now='2026-12-01T03:00:00Z', events=[event])
    assert state['nodes'][0]['state'] == 'SUCCEEDED'
    assert len(handler.calls) == 1
    new = dict(event, period='revision-43')
    state = coordinator.tick(definition, now='2026-12-01T03:00:00Z', events=[new])
    assert state['nodes'][1]['state'] == 'EXPIRED'
    assert len(handler.calls) == 1


def test_event_identity_and_resource_rejection(tmp_path):
    coordinator, handler = setup(tmp_path)
    definition = contract([node('snapshot')])
    definition['trigger'] = dict(kind='event', event='parameters_available',
                                 start='2026-12-01T00:00:00Z')
    event = dict(type='parameters_available', period='revision-42',
                 due_at='2026-12-01T01:00:00Z', knowledge_cutoff='2026-12-01T01:00:00Z')
    definition['nodes'][0]['resources']['memory_mb'] = 1000
    state = coordinator.tick(definition, now='2026-12-01T02:00:00Z', events=[event, event])
    assert len(state['occurrences']) == 1
    assert state['nodes'][0]['state'] == 'BLOCKED'
    assert state['nodes'][0]['reason'] == 'RESOURCE_BUDGET_EXCEEDED'
    assert handler.calls == []
