"""Diagnostic-only maintenance identities and recoverable evidence."""
import json

import pytest

from factorlab.experiments.maintenance import NotReady, identity
from factorlab.experiments.maintenance_model_drift import ModelDriftHandler
from factorlab.experiments.maintenance_models import build_contract


@pytest.fixture
def context(tmp_path):
    definition = dict(schema_version=1, qualification='HISTORICAL_REUSE', protocol={},
        as_of='2025-01-05T00:00:00Z', feature_id='features', data_id='data',
        train_start='2024-01-01', train_end='2024-12-31', expected_assets=['A'], mode='diagnostic')
    (tmp_path / 'definition.json').write_text(json.dumps(definition))
    (tmp_path / 'data.json').write_text(json.dumps(dict(schema_version=1, vintage='one')))
    snapshot = dict(available_at='2025-01-05T00:00:00Z', knowledge_cutoff='2025-01-05T00:00:00Z',
                    inputs=dict(definition='definition.json', data='data.json'))
    (tmp_path / 'snapshot.json').write_text(json.dumps(snapshot))
    return dict(node=dict(parameters=dict(diagnostic='ridge'), resources=dict(memory_mb=512)), configuration=dict(
        diagnostics=dict(ridge=dict(snapshots={'p': str(tmp_path / 'snapshot.json')}))),
        period='p', now='2025-01-06T00:00:00Z', knowledge_cutoff='2025-01-05T00:00:00Z')


def test_diagnostics_only_contract_has_no_producer_nodes(context):
    config = dict(context['configuration'], id='diagnostics', version='1',
        node_resources=dict(cpu=1, memory_mb=512), retry=dict(attempts=1),
        start='2025-01-01T00:00:00Z', periods=[])
    contract = build_contract(config)
    assert [node['handler'] for node in contract['nodes']] == ['model_drift']
    assert contract['nodes'][0]['depends_on'] == []


def test_changed_label_vintage_and_protocol_change_work_identity(context):
    handler = ModelDriftHandler()
    first = handler.prepare(context)
    path = first.payload['paths']['data']
    with open(path, 'w') as stream:
        json.dump(dict(schema_version=1, vintage='two'), stream)
    second = handler.prepare(context)
    assert identity(first.inputs) != identity(second.inputs)
    path = second.payload['paths']['definition']
    definition = json.loads(open(path).read())
    definition['protocol'] = dict(window_days=20)
    with open(path, 'w') as stream:
        json.dump(definition, stream)
    third = handler.prepare(context)
    assert third.parameters['protocol'] != second.parameters['protocol']
    with pytest.raises(ValueError, match='input changed'):
        handler.recover(first, __import__('pathlib').Path(path).parent, 'job')


def test_availability_and_knowledge_cutoff(context):
    handler = ModelDriftHandler()
    context['now'] = '2025-01-04T00:00:00Z'
    with pytest.raises(NotReady):
        handler.prepare(context)
    context['now'] = '2025-01-06T00:00:00Z'
    context['knowledge_cutoff'] = '2025-01-04T00:00:00Z'
    with pytest.raises(ValueError, match='vintage'):
        handler.prepare(context)


def test_execution_recovery_and_artifact_mutation(context, tmp_path, monkeypatch):
    import factorlab.experiments.maintenance_model_drift as maintenance
    def run(inputs, directory):
        for name in ('definition.json', 'study.json'):
            (directory / name).write_text('{"status":"OK"}')
        return dict(automatic_actions=False)
    monkeypatch.setattr(maintenance, 'run_model_drift', run)
    handler = ModelDriftHandler()
    work = handler.prepare(context)
    output = tmp_path / 'out'
    output.mkdir()
    assert handler.recover(work, output, 'job') is None
    receipt = handler.execute(work, output, 'job')
    assert handler.recover(work, output, 'job') == receipt
    (output / 'study.json').write_text('{"status":"CHANGED"}')
    with pytest.raises(ValueError, match='artifact changed'):
        handler.recover(work, output, 'job')
