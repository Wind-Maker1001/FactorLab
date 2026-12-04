import json

import pandas as pd
import pytest

from factorlab.experiments.maintenance import Coordinator, MaintenanceStore, NotReady, Registry, Work, validate_contract
from factorlab.experiments.maintenance_model_selection import ModelSelectionHandler
from factorlab.models.receipts import PredictionProvenance, receipt_from_scores


def candidate(tmp_path, name, model_ttl='2026-12-10T00:00:00Z'):
    provenance = PredictionProvenance(model_id=name, implementation_id='v1', artifact_id=name,
        training_data_id='data', feature_id='x', prediction_data_id='prediction',
        training_cutoff='2026-11-01', training_completed_at='2026-11-02T00:00:00Z',
        artifact_available_at='2026-11-02T00:00:00Z', max_label_exit='2026-10-31',
        role='inference', score_semantics='ranking', qualification='REAL_CANDIDATE',
        experiment_id='e', window_id='w')
    receipt = receipt_from_scores(provenance, pd.DataFrame([dict(date='2026-12-01', symbol='A', score=1.)]),
        generated_at='2026-11-30T00:00:00Z', available_at='2026-11-30T00:00:00Z')
    path = tmp_path / (name + '.json')
    receipt.save(path)
    return dict(receipt_path=str(path), receipt_id=receipt.receipt_id,
                model_valid_until=model_ttl, prediction_valid_until='2026-12-05T00:00:00Z')


def test_expiry_fallback_and_durable_selection(tmp_path):
    old = candidate(tmp_path, 'old')
    expired = candidate(tmp_path, 'new', '2026-12-01T00:00:00Z')
    spec = dict(rolling={}, decisions=[dict(date='2026-12-01', decision_at='2026-12-01T20:00:00Z')],
                universe=[dict(date='2026-12-01', symbol='A'), dict(date='2026-12-01', symbol='B')],
                candidates=[old, expired])
    handler = ModelSelectionHandler()
    context = dict(node={'parameters': {'definition': spec}}, dependencies={})
    work = handler.prepare(context)
    output = tmp_path / 'selection'
    result = handler.execute(work, output, 'operation')
    assert result['receipt_id'] == old['receipt_id']
    assert handler.recover(work, output, 'operation') == result
    # A later current publication cannot replace an already committed choice.
    context['dependencies']['current'] = expired
    assert handler.execute(work, output, 'operation') == result
    audit = json.loads((output / 'selection.json').read_text())
    assert any(row['reason'] == 'expired_model' for row in audit['expiry'])
    spec['candidates'] = [expired]
    with pytest.raises(NotReady, match='expired_model'):
        handler.execute(handler.prepare(context), tmp_path / 'expired', 'expired')


@pytest.mark.parametrize('optional_state', ['waiting', 'blocked', 'succeeded'])
def test_optional_dependency_does_not_block(tmp_path, optional_state):
    class Handler:
        def prepare(self, context):
            if context['node']['id'] == 'source':
                if optional_state == 'waiting':
                    raise NotReady('waiting')
                if optional_state == 'blocked':
                    raise ValueError('blocked')
            else:
                assert set(context['dependencies']) <= ({'source'} if optional_state == 'succeeded' else set())
            return Work(inputs={'name': context['node']['id']}, parameters={}, payload={})
        def recover(self, *args):
            return None
        def execute(self, work, directory, operation):
            return {'id': work.inputs['name']}
    def node(name):
        return dict(id=name, handler='h', version='1', depends_on=[], parameters={},
                    resources=dict(cpu=1, memory_mb=1), retry=dict(attempts=1, backoff_seconds=0))
    registry = Registry()
    registry.register('h', '1', Handler())
    nodes = [node('source'), node('selection')]
    nodes[1]['optional_depends_on'] = ['source']
    contract = dict(schema_version=1, id='test', version='1', nodes=nodes,
        trigger=dict(kind='interval', start='2026-12-01T00:00:00Z', seconds=86400, catchup_limit=1))
    coordinator = Coordinator(MaintenanceStore(tmp_path / 'state.sqlite'), registry,
                              tmp_path / 'jobs', cpu=1, memory_mb=1)
    state = coordinator.tick(contract, now='2026-12-01T01:00:00Z')
    assert next(n for n in state['nodes'] if n['name'] == 'selection')['state'] == 'SUCCEEDED'
    nodes[0]['optional_depends_on'] = ['selection']
    with pytest.raises(ValueError, match='topologically'):
        validate_contract(contract, registry)
