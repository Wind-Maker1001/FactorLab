"""Model lifecycle maintenance uses existing shared jobs and external receipts."""
from dataclasses import asdict
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from factorlab.dataset.identity import file_hash
from factorlab.experiments.maintenance import Coordinator, MaintenanceStore, Registry, encode, identity
from factorlab.experiments.maintenance_models import build_contract, register
from factorlab.experiments.model_lifecycle_tasks import run_model_lifecycle
from factorlab.models.factory import FeatureRef, ModelSpec


def fixture_configuration(root, kinds=('ridge',)):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    dates = pd.bdate_range('2020-01-01', periods=15)
    rows = [(date, symbol, float(i + j), float(i - j) / 10, dates[min(i + 1, 14)])
            for i, date in enumerate(dates) for j, symbol in enumerate(('A', 'B', 'C'))]
    data = pd.DataFrame(rows, columns=['date', 'symbol', 'signal', 'target', 'exit_date'])
    data['available_at'] = data['date'].dt.tz_localize('UTC') + pd.Timedelta(hours=16)
    data.to_parquet(root / 'data.parquet', index=False)
    models = {}
    for kind in kinds:
        parameters = ({'weights': {'signal': 1.0}} if kind == 'factor_score' else
                      {'alpha': 1.0} if kind == 'ridge' else
                      {'n_estimators': 3, 'min_child_samples': 2} if kind == 'lightgbm' else
                      {'n_estimators': 3})
        spec = dict(model_id=kind, implementation_version='legacy-v1' if kind == 'factor_score' else 'training-v1', parameters=parameters,
                    features=[asdict(FeatureRef.legacy('signal'))], seed=None if kind == 'factor_score' else 7, threads=1,
                    profile_id='research_v2')
        train = dict(schema_version=1, model_spec=spec, availability_column='available_at',
                     input_sha256=dict(data=file_hash(root / 'data.parquet')),
                     calendar=[str(date.date()) for date in dates],
                     train_keys=[[str(d.date()), s] for d in dates[:7] for s in ('A', 'B', 'C')],
                     train_decision_times=[str(d.date()) + 'T16:00:00Z'
                                           for d in dates[:7] for _ in ('A', 'B', 'C')],
                     validation_keys=[], decision_cutoff='2020-01-13', mature_label_boundary='2020-01-13',
                     label_column='target', label_exit_column='exit_date')
        (root / f'{kind}-train.json').write_text(encode(train))
        snapshots = {}
        for cycle, target in enumerate(dates[10:12]):
            period = str(target.date())
            inference = dict(schema_version=1, model_spec=spec,
                             availability_column='available_at', input_sha256=train['input_sha256'],
                             calendar=train['calendar'], target_keys=[[period, s] for s in ('A', 'B', 'C')],
                             decision_times=[period + 'T16:00:00Z'] * 3,
                             replay_available_at=period + 'T16:00:00Z',
                             provenance=dict(model_id=kind, implementation_id='training-v1', artifact_id='pending',
                                 training_data_id=train['input_sha256']['data'], feature_id=identity(spec['features']),
                                 prediction_data_id=train['input_sha256']['data'], training_cutoff='2020-01-13',
                                 training_completed_at=None, artifact_available_at=None, max_label_exit='2020-01-10',
                                 role='inference', score_semantics='ranking_score', qualification='HISTORICAL_REUSE_PSEUDO_OOS',
                                 experiment_id='maintenance-fixture', window_id='train-0'))
            (root / f'{kind}-infer-{cycle}.json').write_text(encode(inference))
            snapshot = dict(available_at=period + 'T17:00:00Z', knowledge_cutoff=period + 'T16:00:00Z',
                training_cutoff=train['decision_cutoff'],
                train=dict(inputs=dict(definition=f'{kind}-train.json', data='data.parquet')),
                infer=dict(inputs=dict(definition=f'{kind}-infer-{cycle}.json', data='data.parquet')),
                model_valid_until='2099-01-01T00:00:00Z', prediction_valid_until='2099-01-01T00:00:00Z',
                freeze=dict(model_name=kind, params=parameters, feature_names=['signal'], target='target',
                    training_asof='2020-01-13', training_window=['2020-01-01', '2020-01-09'],
                    max_label_exit_date='2020-01-10', training_rows=21, seed=7,
                    universe_version='a' * 64))
            snapshot_path = root / f'{kind}-snapshot-{cycle}.json'
            snapshot_path.write_text(encode(snapshot))
            snapshots[period] = str(snapshot_path)
        models[kind] = dict(snapshots=snapshots, resources=dict(cpu=1, memory_mb=1024))
    return dict(id='model-fixture', version='1', start='2020-01-01T00:00:00Z', commit='a' * 40,
                periods=[dict(period=str(d.date()), due_at=str(d.date()) + 'T17:00:00Z',
                              knowledge_cutoff=str(d.date()) + 'T16:00:00Z') for d in dates[10:12]],
                models=models, node_resources=dict(cpu=1, memory_mb=128),
                retry=dict(attempts=3, backoff_seconds=1), timeout_seconds=60)


def local_dispatch(calls, record_receipts):
    def dispatch(manifest_path, output):
        manifest = json.loads(Path(manifest_path).read_text())
        output.mkdir(parents=True)
        for task in manifest['tasks']:
            calls.append(task['parameters']['stage'])
            inputs = {key: Path(manifest_path).parent / path for key, path in task['inputs'].items()}
            run_model_lifecycle(inputs, output / task['id'], **task['parameters'])
        record_receipts(manifest_path, output)
        state = dict(state='SUCCEEDED', commit=manifest['commit'])
        (output / 'state.json').write_text(encode(state))
        return state
    return dispatch


def test_binary_maintenance_reuses_existing_train_and_infer_jobs(tmp_path, research_task_receipts):
    source = tmp_path / 'inputs'
    config = fixture_configuration(source)
    data = pd.read_parquet(source / 'data.parquet')
    data['target'] = (data.index % 2).astype(int)
    data.to_parquet(source / 'data.parquet', index=False)
    for path in source.glob('ridge-*.json'):
        value = json.loads(path.read_text())
        if 'model_spec' not in value:
            value['freeze'].update(model_name='logistic', params={'penalty': 'l2'})
            path.write_text(encode(value))
            continue
        value['model_spec'].update(model_id='logistic', implementation_version='binary-v1',
                                   parameters={'penalty': 'l2'})
        value['input_sha256']['data'] = file_hash(source / 'data.parquet')
        if 'provenance' in value:
            value['provenance'].update(model_id='logistic', implementation_id='binary-v1',
                score_semantics='binary_probability')
        path.write_text(encode(value))
    registry, calls = Registry(), []
    register(registry, dispatch=local_dispatch(calls, research_task_receipts('a' * 40)))
    store = MaintenanceStore(tmp_path / 'maintenance.sqlite')
    coordinator = Coordinator(store, registry, tmp_path / 'jobs', cpu=2, memory_mb=4096, workers=2)
    result = coordinator.tick(build_contract(config), now='2026-12-05T00:00:00Z')
    assert all(row['state'] == 'SUCCEEDED' for row in result['nodes']), result['nodes']
    assert calls.count('train') == 1 and calls.count('infer') == 2


def test_two_cycles_share_training_and_repeated_tick(tmp_path, monkeypatch, research_task_receipts):
    source = tmp_path / 'inputs'
    config = fixture_configuration(source)
    original_files = {path.relative_to(source): file_hash(path) for path in source.rglob('*') if path.is_file()}
    original_open = Path.open

    def readonly_source(path, mode='r', *args, **kwargs):
        if path.is_relative_to(source) and any(flag in mode for flag in 'wax+'):
            raise PermissionError('Frozen source is read-only')
        return original_open(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, 'open', readonly_source)
    registry, calls = Registry(), []
    register(registry, dispatch=local_dispatch(calls, research_task_receipts('a' * 40)))
    store = MaintenanceStore(tmp_path / 'maintenance.sqlite')
    coordinator = Coordinator(store, registry, tmp_path / 'jobs', cpu=2, memory_mb=4096, workers=2)
    contract = build_contract(config)
    first = coordinator.tick(contract, now='2026-12-05T00:00:00Z')
    assert all(row['state'] == 'SUCCEEDED' for row in first['nodes']), first['nodes']
    assert calls.count('train') == 1
    assert calls.count('infer') == 2
    again = coordinator.tick(contract, now='2026-12-05T00:00:01Z')
    assert len(again['jobs']) == len(first['jobs'])
    assert calls == ['train', 'infer', 'infer']
    assert {path.relative_to(source): file_hash(path) for path in source.rglob('*') if path.is_file()} == original_files
    for path in (tmp_path / 'jobs').rglob('data.parquet'):
        assert path.samefile(source / 'data.parquet')


def test_factor_score_initializes_without_training_worker(tmp_path, monkeypatch, research_task_receipts):
    from factorlab.models.factor_score import FactorScoreModel

    def no_fit(*args, **kwargs):
        raise AssertionError('Fixed model must not fit or train')

    monkeypatch.setattr(FactorScoreModel, 'fit', no_fit)
    monkeypatch.setattr(FactorScoreModel, 'train', no_fit)
    config = fixture_configuration(tmp_path / 'inputs', kinds=('factor_score',))
    config['models']['factor_score']['kind'] = 'factor_score'
    calls, registry = [], Registry()
    register(registry, dispatch=local_dispatch(calls, research_task_receipts('a' * 40)))
    result = Coordinator(MaintenanceStore(tmp_path / 'fixed.sqlite'), registry,
        tmp_path / 'jobs', cpu=2, memory_mb=4096).tick(
            build_contract(config), now='2026-12-05T00:00:00Z')
    assert all(row['state'] == 'SUCCEEDED' for row in result['nodes']), result['nodes']
    assert calls == ['infer', 'infer']
    evidence = list((tmp_path / 'jobs').rglob('initialization.json'))
    assert len(evidence) == 1
    assert 'training_result' not in json.loads(evidence[0].read_text())


def test_inference_cannot_renew_frozen_model_validity(tmp_path):
    from factorlab.experiments.maintenance_models import InferenceInputsHandler
    context = dict(node=dict(parameters=dict(inputs='inputs', model='model')),
                   dependencies=dict(inputs=dict(model_valid_until='2099-01-02T00:00:00Z'),
                                     model=dict(model_valid_until='2099-01-01T00:00:00Z')))
    with pytest.raises(ValueError, match='cannot renew'):
        InferenceInputsHandler().prepare(context)


def test_selection_missing_current_waits_without_consuming_attempt(tmp_path):
    config = fixture_configuration(tmp_path / 'inputs')
    config['models']['ridge']['snapshots'] = {}
    config['models']['ridge']['selection'] = {
        row['period']: dict(rolling=dict(mode='historical_replay'), candidates=[],
            decisions=[dict(date=row['period'], decision_at=row['due_at'])],
            universe=[dict(date=row['period'], symbol='A')]) for row in config['periods']}
    registry = Registry()
    register(registry)
    result = Coordinator(MaintenanceStore(tmp_path / 'selection.sqlite'), registry,
        tmp_path / 'jobs', cpu=2, memory_mb=4096).tick(
            build_contract(config), now='2026-12-05T00:00:00Z')
    selected = [row for row in result['nodes'] if row['name'] == 'ridge']
    assert all(row['reason'] == 'missing_prediction' for row in selected)
    assert not result['jobs']


def test_missing_cycle_data_waits_without_retry(tmp_path):
    config = fixture_configuration(tmp_path / 'inputs')
    config['models']['ridge']['snapshots'] = {}
    registry = Registry()
    register(registry)
    store = MaintenanceStore(tmp_path / 'maintenance.sqlite')
    result = Coordinator(store, registry, tmp_path / 'jobs', cpu=2, memory_mb=4096).tick(
        build_contract(config), now='2026-12-05T00:00:00Z')
    assert not result['jobs']
    assert any(row['reason'] == 'missing_model_inputs' for row in result['nodes'])
