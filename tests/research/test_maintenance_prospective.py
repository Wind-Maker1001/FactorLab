import json
from pathlib import Path

import pandas as pd
import pytest

from factorlab.experiments.maintenance import NotReady, Work, identity
from factorlab.experiments.maintenance_prospective import (
    ProspectivePublishHandler, MaturePredictionHandler, IncrementalSupplyHandler, build_contract,
)


def publication_context(tmp_path):
    payload = dict(schema='FACTORLAB_PREDICTION_RECEIPT_V1', provenance={}, source_ids=[], predictions=[])
    receipt_id = identity(payload)
    source = tmp_path / 'source.json'
    source.write_text(json.dumps(dict(payload, receipt_id=receipt_id)))
    return dict(now='2026-12-05T00:00:00Z', node=dict(parameters=dict(dependency='ridge')),
                dependencies=dict(ridge=dict(receipt_id=receipt_id, receipt_path=str(source),
                    model_valid_until='2027-01-01T00:00:00Z', prediction_valid_until='2026-12-06T00:00:00Z')))


def test_recover_publication_after_expiry_without_republishing(tmp_path):
    clock = ['2026-12-05T00:00:00Z']
    handler = ProspectivePublishHandler(tmp_path / 'published', clock=lambda: clock[0])
    work = handler.prepare(publication_context(tmp_path))
    published = handler.execute(work, tmp_path, 'publication')
    (tmp_path / 'source.json').unlink()
    clock[0] = '2027-02-01T00:00:00Z'
    assert handler.recover(work, tmp_path, 'publication') == published
    assert published['valid_at_publication']
    assert published['published_at'] == '2026-12-05T00:00:00+00:00'
    with pytest.raises(NotReady):
        handler.execute(work, tmp_path, 'new-publication')


def test_crash_before_publication_clock_never_backdates(tmp_path):
    from factorlab.experiments.maintenance_model_delivery import _publish
    clock = ['2026-12-05T00:00:00Z']
    handler = ProspectivePublishHandler(tmp_path / 'published', clock=lambda: clock[0])
    work = handler.prepare(publication_context(tmp_path))
    _publish(work.payload['receipt_path'], handler._path('crashed'), work.inputs['receipt_id'])
    clock[0] = '2026-12-07T00:00:00Z'
    receipt = handler.recover(work, tmp_path, 'crashed')
    assert receipt['published_at'] == '2026-12-07T00:00:00+00:00'
    assert not receipt['valid_at_publication']


def test_publication_audit_cannot_change_identity(tmp_path):
    handler = ProspectivePublishHandler(tmp_path / 'published', clock=lambda: '2026-12-05T00:00:00Z')
    work = handler.prepare(publication_context(tmp_path))
    receipt = handler.execute(work, tmp_path, 'published')
    path = Path(receipt['publication_path'])
    content = json.loads(path.read_text())
    content['operation'] = 'different'
    path.write_text(json.dumps(content))
    with pytest.raises(ValueError, match='identity differs'):
        handler.recover(work, tmp_path, 'published')


@pytest.mark.parametrize('missing', [False, True])
def test_maturity_waits_for_prediction_keys_not_unrelated_rows(tmp_path, monkeypatch, missing):
    from types import SimpleNamespace
    from factorlab.models.receipts import PredictionReceipt
    targets = pd.DataFrame(dict(date=pd.to_datetime(['2026-12-01']), symbol=['A']))
    monkeypatch.setattr(PredictionReceipt, 'load', lambda *a, **k: SimpleNamespace(predictions=targets))
    labels = pd.DataFrame(dict(date=pd.to_datetime(['2026-12-01']), symbol=['B' if missing else 'A'],
                               label=[1.], label_exit=[pd.NaT], available_at=[pd.NaT]))
    path = tmp_path / 'labels.parquet'
    labels.to_parquet(path)
    context = dict(now='2026-12-05T00:00:00Z', period='cycle',
                   node=dict(parameters=dict(model='ridge')),
                   configuration=dict(observation=dict(ridge=dict(labels=dict(cycle=str(path))))),
                   dependencies=dict(ridge_publish=dict(receipt_path='prediction.json', receipt_id='receipt')))
    with pytest.raises(NotReady, match='labels_not_mature'):
        MaturePredictionHandler().prepare(context)


@pytest.mark.parametrize('mismatch', ['artifact_id', 'feature_id', 'model_id', 'parameter_id', 'preprocessor_id'])
def test_inference_cannot_switch_frozen_identity(monkeypatch, mismatch):
    from factorlab.experiments import maintenance_models as models
    from factorlab.experiments import maintenance_prospective as prospective
    definition = dict(provenance=dict(model_id='ridge', artifact_id='artifact', feature_id='features'),
                      model_spec=dict(parameters={'alpha': 1.}))
    protocol = dict(model_id='ridge', artifact_id='artifact', feature_id='features',
                    parameter_id=identity({'alpha': 1.}), preprocessor_id='NONE')
    protocol[mismatch] = 'changed'
    monkeypatch.setattr(models.InputHandler, 'prepare', lambda *a: Work({}, {}, dict(definition=definition)))
    monkeypatch.setattr(prospective, '_protocol', lambda *a: protocol)
    context = dict(period='cycle', node=dict(parameters=dict(stage='infer', model='ridge')),
                   configuration=dict(observation=dict(ridge={'protocol_path': 'frozen.json'})))
    with pytest.raises(ValueError, match='frozen observation'):
        prospective.VersionedInputHandler().prepare(context)


def test_actual_reloaded_artifact_is_checked_before_inference(monkeypatch):
    from factorlab.experiments import maintenance_models as models
    from factorlab.experiments import maintenance_prospective as prospective
    work = Work({}, dict(definition=dict(provenance=dict(artifact_id='actual'))),
                dict(source=dict(prospective_protocol=dict(artifact_id='stale'))))
    monkeypatch.setattr(models.InferenceInputsHandler, 'prepare', lambda *a: work)
    with pytest.raises(ValueError, match='Reloaded checkpoint differs'):
        prospective.ProspectiveInferenceInputsHandler().prepare({})


def test_unrelated_immature_label_does_not_block_target(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from factorlab.models.receipts import PredictionReceipt
    from factorlab.forward import prospective
    targets = pd.DataFrame(dict(date=pd.to_datetime(['2026-12-01']), symbol=['A']))
    monkeypatch.setattr(PredictionReceipt, 'load', lambda *a, **k: SimpleNamespace(predictions=targets))
    frozen = dict(model_id='ridge', artifact_id='artifact', feature_id='features', preprocessor_id='NONE',
                  evaluation=dict(prediction_arguments={}))
    provenance = SimpleNamespace(model_id='ridge', artifact_id='artifact', feature_id='features', preprocessor_id=None)
    monkeypatch.setattr(PredictionReceipt, 'load', lambda *a, **k: SimpleNamespace(predictions=targets, provenance=provenance))
    monkeypatch.setattr(prospective, 'load_contract', lambda _: frozen)
    labels = pd.DataFrame(dict(date=pd.to_datetime(['2026-12-01'] * 2), symbol=['A', 'B'],
        label=[1., 2.], label_exit=pd.to_datetime(['2026-12-02T00:00Z', None], utc=True),
        available_at=pd.to_datetime(['2026-12-03T00:00Z', None], utc=True)))
    path = tmp_path / 'labels.parquet'
    labels.to_parquet(path)
    prediction = tmp_path / 'prediction.json'
    prediction.write_text('{}')
    context = dict(now='2026-12-05T00:00:00Z', period='cycle',
        node=dict(parameters=dict(model='ridge')),
        configuration=dict(observation=dict(ridge=dict(labels=dict(cycle=str(path)),
            protocol_path='protocol.json', evaluation={}))),
        dependencies=dict(ridge_publish=dict(receipt_path=str(prediction), receipt_id='receipt',
            publication_sha256='publication')))
    work = MaturePredictionHandler().prepare(context)
    assert work.parameters['pending_labels'] == 0
    context['configuration']['observation']['ridge']['evaluation'] = {'horizon_days': 99}
    with pytest.raises(ValueError, match='Evaluation differs'):
        MaturePredictionHandler().prepare(context)
    context['configuration']['observation']['ridge']['evaluation'] = {}
    provenance.artifact_id = 'unrelated'
    with pytest.raises(ValueError, match='Prediction differs'):
        MaturePredictionHandler().prepare(context)


def test_supply_recovery_after_version_commit_without_maintenance_receipt(tmp_path):
    source = tmp_path / 'normalized'
    (source / 'BTCUSDT').mkdir(parents=True)
    frame = pd.DataFrame(dict(open_time=pd.to_datetime(['2026-12-05T00:00Z']), close=[10.]))
    frame.to_parquet(source / 'BTCUSDT/bars_1h.parquet', index=False)
    (source / 'qualification_manifest.json').write_text(json.dumps(dict(
        symbols={'BTCUSDT': {}}, datasets=['bars_1h'])))
    ctx = dict(period='p', now='2026-12-06T00:00:00Z', node=dict(parameters=dict(model='ridge')),
               configuration=dict(observation=dict(ridge=dict(updates=dict(p=dict(
                   normalized_root=str(source), root=str(tmp_path / 'versions')))))))
    handler = IncrementalSupplyHandler()
    work = handler.prepare(ctx)
    from factorlab.research.data_versions import DataVersionStore
    committed = DataVersionStore(tmp_path / 'versions').update(source)
    directory = tmp_path / 'operation'
    directory.mkdir()
    receipt = handler.execute(work, directory, 'stable')
    assert receipt['version'] == committed['version_id']
    assert handler.recover(work, directory, 'stable') == receipt
    assert handler.execute(work, directory, 'stable') == receipt


def test_supply_commit_recovers_after_process_exit(tmp_path):
    import subprocess
    import sys
    source = tmp_path / 'normalized'
    (source / 'BTCUSDT').mkdir(parents=True)
    pd.DataFrame(dict(open_time=pd.to_datetime(['2026-12-05T00:00Z']), close=[10.])).to_parquet(
        source / 'BTCUSDT/bars_1h.parquet', index=False)
    (source / 'qualification_manifest.json').write_text(json.dumps(dict(
        symbols={'BTCUSDT': {}}, datasets=['bars_1h'])))
    root = tmp_path / 'versions'
    package_root = Path(__file__).resolve().parents[2] / 'src'
    script = ('import sys,os; sys.path.insert(0,sys.argv[1]); '
              'from factorlab.research.data_versions import DataVersionStore; '
              'DataVersionStore(sys.argv[2]).update(sys.argv[3]); os._exit(77)')
    crashed = subprocess.run([sys.executable, '-I', '-c', script, str(package_root), str(root), str(source)])
    assert crashed.returncode == 77
    from factorlab.research.data_versions import DataVersionStore
    original = DataVersionStore(root).manifest()['version_id']
    context = dict(period='p', now='2026-12-06T00:00:00Z', node=dict(parameters=dict(model='ridge')),
        configuration=dict(observation=dict(ridge=dict(updates=dict(p=dict(
            normalized_root=str(source), root=str(root)))))))
    handler = IncrementalSupplyHandler()
    work = handler.prepare(context)
    directory = tmp_path / 'operation'
    directory.mkdir()
    result = handler.execute(work, directory, 'recovered')
    assert result['version'] == original
    assert handler.recover(work, directory, 'recovered') == result


def test_supply_mutation_before_commit_rejected(tmp_path):
    source = tmp_path / 'normalized'
    source.mkdir()
    path = source / 'qualification_manifest.json'
    path.write_text(json.dumps(dict(symbols={}, datasets=[])))
    ctx = dict(period='p', now='2026-12-06T00:00:00Z', node=dict(parameters=dict(model='ridge')),
               configuration=dict(observation=dict(ridge=dict(updates=dict(p=dict(
                   normalized_root=str(source), root=str(tmp_path / 'versions')))))))
    handler = IncrementalSupplyHandler()
    work = handler.prepare(ctx)
    path.write_text(json.dumps(dict(symbols={}, datasets=[], revision=True)))
    with pytest.raises(ValueError, match='source changed'):
        handler.execute(work, tmp_path, 'operation')


def test_research_provider_rejects_deployment_consumer():
    with pytest.raises(ValueError, match='does not activate'):
        build_contract(dict(consumers=dict(production={})))
