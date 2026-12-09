import hashlib
import json

import numpy as np
import pandas as pd
import pytest

from factorlab.dataset.identity import file_hash
from factorlab.experiments.model_lifecycle_tasks import load_checkpoint, run_model_lifecycle
from factorlab.models.receipts import PredictionReceipt


def definition(tmp_path):
    dates = pd.date_range('2024-01-01', periods=8)
    data = pd.DataFrame({'date': dates, 'symbol': ['A'] * 8,
                         'x': np.arange(8.), 'label': np.arange(8.) * 2,
                         'exit': dates, 'available_at': dates.tz_localize('UTC') + pd.Timedelta(hours=16)})
    path = tmp_path / 'data.parquet'
    data.to_parquet(path)
    spec = dict(model_id='ridge', implementation_version='training-v1', parameters={},
                features=[dict(column='x', factor_id='x', version='v1', definition_hash='abc')],
                seed=7, threads=1, profile_id='research_v2')
    value = dict(schema_version=1, model_spec=spec, input_sha256={'data': file_hash(path)},
                 calendar=[str(d.date()) for d in dates],
                 train_keys=[[str(d.date()), 'A'] for d in dates[:4]],
                 validation_keys=[[str(d.date()), 'A'] for d in dates[4:6]],
                 decision_cutoff='2024-01-07', mature_label_boundary='2024-01-06',
                 label_column='label', label_exit_column='exit')
    return path, value


def test_train_reload_infer_preserves_checkpoint_and_clocks(tmp_path):
    data, value = definition(tmp_path)
    source = tmp_path / 'definition.json'
    source.write_text(json.dumps(value))
    trained = tmp_path / 'train'
    report = run_model_lifecycle({'definition': source, 'data': data}, trained, stage='train')
    training = json.loads((trained / 'training.json').read_text())
    checkpoint = trained / 'checkpoint.npz'
    model = load_checkpoint(checkpoint, value['model_spec'],
                            expected_sha256=report['checkpoint_sha256'], trusted_checkpoint=True)
    assert model.training_context_['max_label_exit'].startswith('2024-01-04')
    assert model.training_context_['selection_used'] is False
    value.update(input_sha256={'data': file_hash(data), 'checkpoint': file_hash(checkpoint)},
                 checkpoint_sha256=report['checkpoint_sha256'], trusted_checkpoint=True,
                 availability_column='available_at',
                 target_keys=[['2024-01-08', 'A']], decision_times=['2024-01-08T21:00:00Z'],
                 replay_available_at='2024-01-08T22:00:00Z',
                 provenance=dict(model_id='ridge', implementation_id='training-v1',
                     artifact_id=report['checkpoint_sha256'], training_data_id=file_hash(data),
                     feature_id='features', prediction_data_id=file_hash(data),
                     training_cutoff='2024-01-07',
                     training_completed_at=training['training_result']['training_completed_at'],
                     artifact_available_at=training['training_result']['available_at'],
                     max_label_exit='2024-01-04', role='inference', score_semantics='ranking',
                     qualification='HISTORICAL_REUSE_PSEUDO_OOS', experiment_id='test', window_id='w'))
    source.write_text(json.dumps(value))
    output = tmp_path / 'infer'
    result = run_model_lifecycle({'definition': source, 'data': data, 'checkpoint': checkpoint},
                                 output, stage='infer')
    receipt = PredictionReceipt.load(output / 'prediction.json', expected_id=result['receipt_id'])
    row = receipt.predictions.iloc[0]
    assert row.generated_at > row.replay_available_at
    fusion = dict(schema_version=1,
        ensemble=dict(name='one', version='v1', members=[dict(member_id='member', weight=1., direction=1)],
                      method='score', minimum_members=1, minimum_security_coverage=1., minimum_cross_section=1),
        input_sha256={'member': file_hash(output / 'prediction.json')},
        receipt_ids={'member': result['receipt_id']}, universe_keys=value['target_keys'],
        experiment_id='test', window_id='w')
    fusion_path = tmp_path / 'fusion.json'
    fusion_path.write_text(json.dumps(fusion))
    fused = run_model_lifecycle({'definition': fusion_path, 'member': output / 'prediction.json'},
                                tmp_path / 'fusion', stage='fuse')
    assert (tmp_path / 'fusion' / 'contributions.parquet').is_file()
    assert PredictionReceipt.load(tmp_path / 'fusion' / 'prediction.json',
                                  expected_id=fused['receipt_id']).predictions.score.iloc[0] == row.score
    with np.load(checkpoint) as packed:
        assert hashlib.sha256(packed['model_bytes'].tobytes()).hexdigest() == report['checkpoint_sha256']


@pytest.mark.parametrize('model_id,parameters', [
    ('logistic', {'penalty': 'none'}), ('logistic', {'penalty': 'l2'}),
    ('lightgbm_classifier', {'n_estimators': 2}),
    ('xgboost_classifier', {'n_estimators': 2})])
def test_binary_lifecycle_training_reload_and_loss_validation(tmp_path, model_id, parameters):
    from factorlab.experiments.model_lifecycle_tasks import validate_inputs
    data, value = definition(tmp_path)
    frame = pd.read_parquet(data)
    frame['label'] = [0, 1] * 4
    frame.to_parquet(data)
    value['input_sha256']['data'] = file_hash(data)
    value['model_spec'].update(model_id=model_id, implementation_version='binary-v1', parameters=parameters)
    source = tmp_path / 'definition.json'
    source.write_text(json.dumps(value))
    inputs = {'definition': source, 'data': data}
    bound, _ = validate_inputs(inputs, 'train')
    assert bound['loss'] == bound['validation_metric'] == 'binary_log_loss'
    report = run_model_lifecycle(inputs, tmp_path / 'train', stage='train')
    model = load_checkpoint(tmp_path / 'train' / 'checkpoint.npz', value['model_spec'],
        expected_sha256=report['checkpoint_sha256'], trusted_checkpoint=True)
    assert model.predict(frame[['x']]).between(0, 1).all()
    assert model.training_context_['loss'] == 'binary_log_loss'
    for field in ('loss', 'validation_metric'):
        value[field] = 'mse'
        source.write_text(json.dumps(value))
        with pytest.raises(ValueError, match='supported by registration'):
            validate_inputs(inputs, 'train')
        del value[field]
    value['provenance'] = {'score_semantics': 'ranking'}
    value['input_sha256']['checkpoint'] = file_hash(tmp_path / 'train' / 'checkpoint.npz')
    source.write_text(json.dumps(value))
    with pytest.raises(ValueError, match='Prediction semantics'):
        validate_inputs(inputs | {'checkpoint': tmp_path / 'train' / 'checkpoint.npz'}, 'infer')


@pytest.mark.parametrize('backend,other', [('lightgbm_classifier', 'xgboost_classifier'),
                                         ('xgboost_classifier', 'lightgbm_classifier')])
def test_shared_binary_class_does_not_alias_checkpoint_backend(tmp_path, backend, other):
    from copy import deepcopy
    from factorlab.models.factory import DEFAULT_CATALOG
    from factorlab.experiments.model_lifecycle_tasks import validate_inputs
    data, value = definition(tmp_path)
    frame = pd.read_parquet(data)
    frame['label'] = [0, 1] * 4
    frame.to_parquet(data)
    value['input_sha256']['data'] = file_hash(data)
    value['model_spec'].update(model_id=backend, implementation_version='binary-v1',
                               parameters={'n_estimators': 2})
    source = tmp_path / 'definition.json'
    source.write_text(json.dumps(value))
    report = run_model_lifecycle({'definition': source, 'data': data}, tmp_path / 'train', stage='train')
    checkpoint = tmp_path / 'train' / 'checkpoint.npz'
    kwargs = dict(expected_sha256=report['checkpoint_sha256'], trusted_checkpoint=True)
    correct = load_checkpoint(checkpoint, value['model_spec'], **kwargs)
    expected = correct.predict(frame[['x']])
    pd.testing.assert_series_equal(load_checkpoint(checkpoint, value['model_spec'], **kwargs).predict(frame[['x']]), expected)
    assert expected.between(0, 1).all()
    assert DEFAULT_CATALOG.resolve(backend, 'binary-v1').effective_parameters(correct)['model_name'] == backend.removesuffix('_classifier')
    wrong = deepcopy(value['model_spec'])
    wrong['model_id'] = other
    with pytest.raises(ValueError, match='Binary estimator differs'):
        load_checkpoint(checkpoint, wrong, **kwargs)
    value.update(input_sha256={'data': file_hash(data), 'checkpoint': file_hash(checkpoint)},
        model_spec=wrong, checkpoint_sha256=report['checkpoint_sha256'], trusted_checkpoint=True,
        provenance={'model_id': other, 'implementation_id': 'binary-v1', 'score_semantics': 'binary_probability'})
    source.write_text(json.dumps(value))
    output = tmp_path / 'wrong-infer'
    with pytest.raises(ValueError, match='Binary estimator differs'):
        run_model_lifecycle({'definition': source, 'data': data, 'checkpoint': checkpoint}, output, stage='infer')
    assert not (output / 'prediction.json').exists()
    value['model_spec']['model_id'] = backend
    source.write_text(json.dumps(value))
    with pytest.raises(ValueError, match='provenance differs'):
        validate_inputs({'definition': source, 'data': data, 'checkpoint': checkpoint}, 'infer')


def test_logistic_penalty_remains_checkpoint_identity(tmp_path):
    data, value = definition(tmp_path)
    frame = pd.read_parquet(data)
    frame['label'] = [0, 1] * 4
    frame.to_parquet(data)
    value['input_sha256']['data'] = file_hash(data)
    value['model_spec'].update(model_id='logistic', implementation_version='binary-v1', parameters={'penalty': 'none'})
    source = tmp_path / 'definition.json'
    source.write_text(json.dumps(value))
    report = run_model_lifecycle({'definition': source, 'data': data}, tmp_path / 'train', stage='train')
    value['model_spec']['parameters']['penalty'] = 'l2'
    with pytest.raises(ValueError, match='Checkpoint parameters differ'):
        load_checkpoint(tmp_path / 'train' / 'checkpoint.npz', value['model_spec'],
            expected_sha256=report['checkpoint_sha256'], trusted_checkpoint=True)


def test_maturity_and_input_identity_fail_before_training(tmp_path):
    data, value = definition(tmp_path)
    source = tmp_path / 'definition.json'
    value['mature_label_boundary'] = '2024-01-03'
    source.write_text(json.dumps(value))
    with pytest.raises(ValueError, match='not mature'):
        run_model_lifecycle({'definition': source, 'data': data}, tmp_path / 'out', stage='train')
    value['input_sha256']['data'] = '0' * 64
    source.write_text(json.dumps(value))
    with pytest.raises(ValueError, match='identity mismatch'):
        run_model_lifecycle({'definition': source, 'data': data}, tmp_path / 'out', stage='train')


def test_validation_cannot_overlap_training(tmp_path):
    data, value = definition(tmp_path)
    value['validation_keys'] = value['train_keys'][-1:]
    source = tmp_path / 'definition.json'
    source.write_text(json.dumps(value))
    with pytest.raises(ValueError, match='strictly precede'):
        run_model_lifecycle({'definition': source, 'data': data}, tmp_path / 'out', stage='train')


@pytest.mark.parametrize('model_id,version,parameters', [
    ('factor_score', 'legacy-v1', {'weights': {'x': 1.}}),
    ('lightgbm', 'training-v1', {'n_estimators': 2, 'min_child_samples': 1}),
    ('xgboost', 'training-v1', {'n_estimators': 2}),
    ('mlp', 'neural-v1', {'hidden_layers': [2], 'max_epochs': 1, 'dropout': 0.}),
    ('gru', 'neural-v1', {'hidden_size': 2, 'sequence_length': 2, 'max_epochs': 1, 'dropout': 0.}),
])
def test_fixed_and_neural_checkpoint_roundtrip(tmp_path, model_id, version, parameters):
    if model_id in {'mlp', 'gru'}:
        pytest.importorskip('torch')
    elif model_id in {'lightgbm', 'xgboost'}:
        pytest.importorskip(model_id)
    data, value = definition(tmp_path)
    value['model_spec'].update(model_id=model_id, implementation_version=version, parameters=parameters)
    if model_id == 'factor_score':
        value['model_spec']['seed'] = None
        value['validation_keys'] = []
    source = tmp_path / 'definition.json'
    source.write_text(json.dumps(value))
    output = tmp_path / 'out'
    result = run_model_lifecycle({'definition': source, 'data': data}, output, stage='train')
    model = load_checkpoint(output / 'checkpoint.npz', value['model_spec'],
                            expected_sha256=result['checkpoint_sha256'], trusted_checkpoint=True)
    assert model.is_fitted
    assert model.training_context_['input_layout'] == ('sequence' if model_id == 'gru' else 'tabular')


def test_runner_manifest_and_execute_task(tmp_path):
    from factorlab.experiments.research_tasks import validate_manifest
    from factorlab.experiments.research_batch import execute_task
    data, value = definition(tmp_path)
    source = tmp_path / 'definition.json'
    source.write_text(json.dumps(value))
    task = dict(id='train', entry='model_lifecycle', parameters={'stage': 'train'},
                inputs={'definition': source.name, 'data': data.name}, device='cpu',
                memory_budget_mb=2048, gpu_memory_limit_mb=None, timeout_seconds=60,
                outputs=['checkpoint.npz', 'training.json'])
    manifest = dict(schema_version=1, commit='a' * 40, timeout_seconds=120, budget_cu=0, tasks=[task])
    validate_manifest(manifest, tmp_path)
    output = tmp_path / 'runner'
    output.mkdir()
    execute_task(task, 'cpu', output, tmp_path, 'a' * 40)
    assert all((output / name).is_file() for name in task['outputs'])
    task['device'] = 'local_gpu'
    with pytest.raises(ValueError, match='CPU-only'):
        validate_manifest(manifest, tmp_path)
    task['device'] = 'cpu'
    value['model_spec'].update(model_id='mlp', implementation_version='neural-v1',
                               parameters={'device': 'cuda'})
    source.write_text(json.dumps(value))
    with pytest.raises(ValueError, match='CPU model backends only'):
        validate_manifest(manifest, tmp_path)
    with pytest.raises(ValueError, match='CPU model backends only'):
        execute_task(task, 'cpu', output, tmp_path, 'a' * 40)
