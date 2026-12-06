"""Exercise review regressions through installed Research Runner tasks."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

import pandas as pd

from factorlab.dataset.identity import file_hash


def write(path, data):
    path.write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8')


def invoke(root, action, *args):
    command = [sys.executable, '-I', '-m', 'factorlab.experiments.research_batch', action, *map(str, args)]
    result = subprocess.run(command, check=True, capture_output=True, text=True)
    report = json.loads(result.stdout)
    write(root / (action + '-receipt.json'), report)
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--commit', required=True)
    args = parser.parse_args()
    root = args.output.resolve()
    root.mkdir(parents=True, exist_ok=False)
    dates = pd.date_range('2024-01-01', periods=8)
    data = pd.DataFrame(dict(date=dates, symbol=['CONTROLLED'] * 8,
        x=range(8), label=[0, 1] * 4, exit=dates))
    path = root / 'data.parquet'
    data.to_parquet(path)
    spec = dict(model_id='logistic', implementation_version='binary-v1',
        parameters={'penalty': 'l2'}, features=[dict(column='x', factor_id='controlled-x',
        version='v1', definition_hash='controlled-x-v1')], seed=7, threads=1, profile_id='research_v2')
    definition = dict(schema_version=1, model_spec=spec, input_sha256={'data': file_hash(path)},
        calendar=[str(d.date()) for d in dates],
        train_keys=[[str(d.date()), 'CONTROLLED'] for d in dates[:4]],
        validation_keys=[[str(d.date()), 'CONTROLLED'] for d in dates[4:6]],
        decision_cutoff='2024-01-07', mature_label_boundary='2024-01-06',
        label_column='label', label_exit_column='exit')
    write(root / 'train.json', definition)
    def task(identifier, stage, inputs, outputs):
        return dict(id=identifier, entry='model_lifecycle', parameters={'stage': stage}, inputs=inputs,
            device='cpu', memory_budget_mb=2048, gpu_memory_limit_mb=None,
            timeout_seconds=120, outputs=outputs)
    def batch(name, tasks):
        manifest = root / (name + '.json')
        write(manifest, dict(schema_version=1, commit=args.commit, timeout_seconds=300, budget_cu=0, tasks=tasks))
        invoke(root, 'validate', '--manifest', manifest, '--json')
        invoke(root, 'local', '--manifest', manifest, '--output', root / name)
    batch('training', [task('controlled-credit-train', 'train',
        {'definition': 'train.json', 'data': 'data.parquet'}, ['training.json', 'checkpoint.npz'])])
    trained = root / 'training' / 'controlled-credit-train'
    training = json.loads((trained / 'training.json').read_text())
    checkpoint = trained / 'checkpoint.npz'
    digest = training['checkpoint_sha256']
    assert training['training_context']['loss'] == 'binary_log_loss'
    definition.update(input_sha256={'data': file_hash(path), 'checkpoint': file_hash(checkpoint)},
        checkpoint_sha256=digest, trusted_checkpoint=True,
        target_keys=[['2024-01-08', 'CONTROLLED']], decision_times=['2024-01-08T21:00:00Z'],
        replay_available_at='2024-01-08T22:00:00Z',
        provenance=dict(model_id='logistic', implementation_id='binary-v1', artifact_id=digest,
            training_data_id=file_hash(path), feature_id='controlled-x-v1', prediction_data_id=file_hash(path),
            training_cutoff='2024-01-07', training_completed_at=training['training_result']['training_completed_at'],
            artifact_available_at=training['training_result']['available_at'], max_label_exit='2024-01-04',
            role='inference', score_semantics='binary_probability', qualification='HISTORICAL_REUSE_PSEUDO_OOS',
            experiment_id='controlled-credit-review', window_id='test'))
    write(root / 'infer.json', definition)
    batch('inference', [task('controlled-credit-infer', 'infer',
        {'definition': 'infer.json', 'data': 'data.parquet',
         'checkpoint': 'training/controlled-credit-train/checkpoint.npz'}, ['prediction.json'])])
    prediction = json.loads((root / 'inference/controlled-credit-infer/prediction.json').read_text())
    invoke(root, 'result', 'controlled-credit-infer', '--tracker', root / 'inference/tracker', '--json')
    observations, events = [], []
    for role, year in enumerate((2017, 2020, 2023)):
        anchor = pd.Timestamp(f'{year}-01-01T00:00:00Z')
        end = anchor + pd.Timedelta(days=30)
        for i in range(40):
            issuer = f'CONTROL-{role}-{i}'
            observations.append(dict(issuer_id=issuer, observation_at=anchor.isoformat(), x=float(i),
                eligibility_start='2010-01-01T00:00:00Z', eligibility_end='2026-01-01T00:00:00Z',
                eligibility_known_at='2010-01-01T00:00:00Z', eligibility_source='CONTROLLED',
                features_available_at=(anchor-pd.Timedelta(days=1)).isoformat(), feature_source='CONTROLLED',
                followup_start=anchor.isoformat(), followup_end=end.isoformat(),
                followup_known_at=end.isoformat(), followup_source='CONTROLLED exhaustive registry',
                coverage_event_types='["company_default"]'))
            if i % 2:
                events.append(dict(issuer_id=issuer, event_id=issuer, event_group_id=issuer,
                    event_type='company_default', occurred_at=(anchor+pd.Timedelta(days=5)).isoformat(),
                    public_at=(anchor+pd.Timedelta(days=6)).isoformat(), source='CONTROLLED'))
    pd.DataFrame(observations).to_csv(root / 'observations.csv', index=False)
    pd.DataFrame(columns=['issuer_id', 'observation_at']).to_csv(root / 'empty.csv', index=False)
    pd.DataFrame(events).to_csv(root / 'events.csv', index=False)
    shared = pd.DataFrame(events)
    shared['event_group_id'] = shared.issuer_id.str.rsplit('-', n=1).str[0]
    shared.to_csv(root / 'shared.csv', index=False)
    credit = dict(schema_version=1, method='pd', qualification='CONTROLLED',
        as_of='2026-01-01T00:00:00Z', target_event='company_default', horizon_days=30,
        label_definition='controlled-first-default-30d', cohort_id='controlled-review', data_version='v1',
        features=['x'], model='logistic', options={'penalty': 'l2'},
        split=dict(train_end='2019-01-01T00:00:00Z', calibration_end='2022-01-01T00:00:00Z',
            test_end='2024-01-01T00:00:00Z', evaluation_as_of='2025-01-01T00:00:00Z'),
        sample_requirements={f'min_{role}_{kind}': (20 if kind == 'events' else 1)
            for role in ('train', 'calibration', 'test') for kind in ('issuers', 'events', 'nonevents')})
    write(root / 'credit-definition.json', credit)
    tasks = []
    for name, datafile, eventfile in [('independent', 'observations.csv', 'events.csv'),
            ('shared', 'observations.csv', 'shared.csv'), ('empty', 'empty.csv', None)]:
        item = task(name, 'train', {}, ['definition.json', 'study.json'])
        item.update(entry='credit_risk', parameters={}, inputs={'definition': 'credit-definition.json', 'data': datafile})
        if eventfile:
            item['inputs']['events'] = eventfile
        tasks.append(item)
    batch('credit', tasks)
    credit_results = {}
    for name in ('independent', 'shared', 'empty'):
        study = json.loads((root / 'credit' / name / 'study.json').read_text())
        credit_results[name] = dict(qualification=study['qualification'],
            split_counts=study['result']['split_counts'], status=study['result']['status'])
        invoke(root, 'result', name, '--tracker', root / 'credit/tracker', '--json')
    assert credit_results['independent']['status'] == 'COMPLETED'
    assert credit_results['shared']['split_counts']['train']['events'] == 1
    assert credit_results['shared']['status'] == credit_results['empty']['status'] == 'DATA_LIMITED'
    write(root / 'acceptance.json', dict(schema_version=1, commit=args.commit, credit=credit_results,
        train_loss=training['training_context']['loss'], prediction=prediction,
        stages=['registered_train_with_validation', 'checkpoint_reload', 'registered_infer', 'tracker_result']))


if __name__ == '__main__':
    main()
