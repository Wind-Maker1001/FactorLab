"""Bounded installed Runner acceptance for binary checkpoint backend identity."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import pandas as pd

from factorlab.dataset.identity import file_hash
from factorlab.experiments.model_lifecycle_tasks import load_checkpoint
from factorlab.models.receipts import PredictionReceipt


def write(path, value):
    path.write_text(json.dumps(value, indent=2) + '\n', encoding='utf-8')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--commit', required=True)
    args = parser.parse_args()
    root = args.output.resolve()
    root.mkdir(parents=True, exist_ok=False)
    dates = pd.date_range('2024-01-01', periods=8)
    frame = pd.DataFrame(dict(date=dates, symbol=['CONTROLLED'] * 8,
        x=np.arange(8.), label=[0, 1] * 4, exit=dates))
    data = root / 'data.parquet'
    frame.to_parquet(data)
    variants = [('lightgbm_classifier', 'binary-v1', {'n_estimators': 2}),
                ('xgboost_classifier', 'binary-v1', {'n_estimators': 2}),
                ('logistic', 'binary-v1', {'penalty': 'none'}),
                ('logistic-l2', 'binary-v1', {'penalty': 'l2'}),
                ('ridge', 'training-v1', {})]
    definitions = {}
    def task(name, stage, definition, checkpoint=None):
        inputs = {'definition': definition, 'data': 'data.parquet'}
        if checkpoint:
            inputs['checkpoint'] = checkpoint
        return dict(id=name, entry='model_lifecycle', parameters={'stage': stage}, inputs=inputs,
            device='cpu', memory_budget_mb=2048, gpu_memory_limit_mb=None, timeout_seconds=120,
            outputs=['training.json', 'checkpoint.npz'] if stage == 'train' else ['prediction.json'])
    def batch(name, tasks, expected):
        manifest = root / (name + '-manifest.json')
        write(manifest, dict(schema_version=1, commit=args.commit, timeout_seconds=600, budget_cu=0, tasks=tasks))
        command = [sys.executable, '-I', '-m', 'factorlab.experiments.research_batch', 'local',
                   '--manifest', str(manifest), '--output', str(root / name)]
        result = subprocess.run(command, capture_output=True, text=True)
        (root / (name + '-stdout.txt')).write_text(result.stdout, encoding='utf-8')
        (root / (name + '-stderr.txt')).write_text(result.stderr, encoding='utf-8')
        state = json.loads((root / name / 'state.json').read_text())
        assert state['state'] == expected, (result.returncode, state, result.stderr)
        return state
    trains = []
    for name, version, options in variants:
        model_id = 'logistic' if name == 'logistic-l2' else name
        spec = dict(model_id=model_id, implementation_version=version, parameters=options,
            features=[dict(column='x', factor_id='controlled-x', version='v1', definition_hash='controlled-x-v1')],
            seed=7, threads=1, profile_id='research_v2')
        value = dict(schema_version=1, model_spec=spec, input_sha256={'data': file_hash(data)},
            calendar=[str(d.date()) for d in dates], train_keys=[[str(d.date()), 'CONTROLLED'] for d in dates[:4]],
            validation_keys=[[str(d.date()), 'CONTROLLED'] for d in dates[4:6]],
            decision_cutoff='2024-01-07', mature_label_boundary='2024-01-06', label_column='label', label_exit_column='exit')
        definitions[name] = value
        write(root / (name + '-train.json'), value)
        trains.append(task(name, 'train', name + '-train.json'))
    batch('training', trains, 'SUCCEEDED')
    inferences, loaded = [], {}
    for name, version, _ in variants:
        value = deepcopy(definitions[name])
        training = json.loads((root / 'training' / name / 'training.json').read_text())
        checkpoint = root / 'training' / name / 'checkpoint.npz'
        digest = training['checkpoint_sha256']
        model = load_checkpoint(checkpoint, value['model_spec'], expected_sha256=digest, trusted_checkpoint=True)
        loaded[name] = float(model.predict(frame[['x']]).iloc[-1])
        value.update(input_sha256={'data': file_hash(data), 'checkpoint': file_hash(checkpoint)},
            checkpoint_sha256=digest, trusted_checkpoint=True, target_keys=[['2024-01-08', 'CONTROLLED']],
            decision_times=['2024-01-08T21:00:00Z'], replay_available_at='2024-01-08T22:00:00Z',
            provenance=dict(model_id=value['model_spec']['model_id'], implementation_id=version, artifact_id=digest,
                training_data_id=file_hash(data), feature_id='controlled-x-v1', prediction_data_id=file_hash(data),
                training_cutoff='2024-01-07', training_completed_at=training['training_result']['training_completed_at'],
                artifact_available_at=training['training_result']['available_at'], max_label_exit='2024-01-04',
                role='inference', score_semantics='ranking' if name == 'ridge' else 'binary_probability',
                qualification='HISTORICAL_REUSE_PSEUDO_OOS', experiment_id='backend-review', window_id='test'))
        definitions[name] = value
        write(root / (name + '-infer.json'), value)
        inferences.append(task(name, 'infer', name + '-infer.json', 'training/' + name + '/checkpoint.npz'))
    batch('inference', inferences, 'SUCCEEDED')
    evidence = {}
    for name, _, _ in variants:
        receipt_path = root / 'inference' / name / 'prediction.json'
        receipt = PredictionReceipt.load(receipt_path,
            expected_id=json.loads(receipt_path.read_text())['receipt_id'])
        score = float(receipt.predictions.score.iloc[0])
        np.testing.assert_allclose(score, loaded[name], rtol=0, atol=1e-15)
        assert name == 'ridge' or 0 <= score <= 1
        evidence[name] = dict(score=score, provenance_model=receipt.provenance.model_id,
                             score_semantics=receipt.provenance.score_semantics, predictions_preserved=True)
    rejections = {}
    for actual, declared in [('lightgbm_classifier', 'xgboost_classifier'), ('xgboost_classifier', 'lightgbm_classifier')]:
        value = deepcopy(definitions[actual])
        value['model_spec']['model_id'] = declared
        value['provenance']['model_id'] = declared
        filename = actual + '-wrong.json'
        write(root / filename, value)
        name = actual + '-wrong'
        batch(name, [task('reject', 'infer', filename, 'training/' + actual + '/checkpoint.npz')], 'FAILED')
        assert not (root / name / 'reject' / 'prediction.json').exists()
        log = (root / name / 'reject' / 'worker.log').read_text()
        assert 'Binary estimator differs from named registration' in log
        rejections[name] = dict(actual=actual, declared=declared, state='FAILED', prediction_emitted=False,
                               reason='Binary estimator differs from named registration')
    write(root / 'acceptance.json', dict(schema_version=1, implementation_commit=args.commit,
        installed_isolated_runner=True, compatible=evidence, incompatible=rejections))


if __name__ == '__main__':
    main()
