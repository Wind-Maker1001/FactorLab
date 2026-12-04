"""Two explicit historical maintenance cycles using unchanged neural checkpoints."""
from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools/evidence'))

import numpy as np
import pandas as pd

from factorlab.dataset.identity import file_hash, frame_hash, json_hash
from factorlab.experiments.maintenance import Coordinator, MaintenanceStore, Registry, encode
from factorlab.experiments.maintenance_models import build_contract, register, PeriodTargetsConsumer
from factorlab.experiments.model_lifecycle_tasks import pack_checkpoint
from factorlab.models.factory import FeatureRef
from factorlab.models.neural import MLPResearchModel, GRUResearchModel
from factorlab.models.receipts import REUSE


def write(path, value):
    Path(path).write_text(encode(value), encoding='utf-8')


def prepare(study, candidate, source, output, commit):
    from p20_03_training_integration import reconstruct_inputs
    output.mkdir(parents=True, exist_ok=False)
    inputs = output / 'inputs'
    inputs.mkdir()
    protocol, original, dataset, calendar = reconstruct_inputs(study, candidate, source)
    dataset.to_parquet(inputs / 'data.parquet', index=False)
    data_hash = file_hash(inputs / 'data.parquet')
    now = datetime.now(timezone.utc)
    expires_model = (now + timedelta(days=7)).isoformat()
    expires_prediction = (now + timedelta(days=1)).isoformat()
    models, originals, targets = {}, {}, None
    calendars = [str(value.date()) for value in calendar]
    for kind, cls in (('mlp', MLPResearchModel), ('gru', GRUResearchModel)):
        job = study / f'{kind}-seed7-cpu'
        path = job / 'models' / f'fold_000_{kind}.pkl'
        model = cls.load(path)
        fold = pd.read_parquet(job / 'folds.parquet').query('fold == 0').iloc[0]
        selected = json.loads(fold.selected_parameters)
        spec = dict(model_id=kind, implementation_version='neural-v1', parameters=selected['parameters'],
                    features=model.training_context_['feature_identity'], seed=7, threads=1, profile_id='research_v2')
        digest = pack_checkpoint(path, inputs / f'{kind}.npz')
        training = dict(schema='FACTORLAB_MODEL_TRAINING_V1', checkpoint_sha256=digest, model_spec=spec,
                        training_result=asdict(model.training_result_), training_context=model.training_context_)
        write(inputs / f'{kind}-training.json', training)
        train_definition = dict(schema_version=1, model_spec=spec, input_sha256=dict(data=data_hash),
                                decision_cutoff=model.training_result_.decision_cutoff)
        write(inputs / f'{kind}-train-definition.json', train_definition)
        scores = pd.read_parquet(job / 'predictions.parquet').query('fold == 0')
        dates = sorted(scores.date.unique())[:3]
        frozen = scores.loc[scores.date.isin(dates), ['date', 'symbol', 'score']].sort_values(['date', 'symbol'])
        frozen.to_parquet(inputs / f'{kind}-expected.parquet', index=False)
        originals[kind] = dict(artifact_id=digest, source_path=str(path), training_result=asdict(model.training_result_),
                              original_context=model.training_context_)
        periods = [str(pd.Timestamp(date).date()) for date in dates[:2]]
        if targets is None:
            targets = periods
        snapshots = {}
        for cycle, period in enumerate(periods):
            rows = frozen.loc[frozen.date.eq(pd.Timestamp(period))]
            keys = [[period, symbol] for symbol in rows.symbol]
            audit = pd.read_parquet(job / 'fit_audit.parquet').query("fold == 0 and stage == 'HISTORICAL_TEST'").iloc[0]
            context = model.training_context_
            provenance = dict(model_id=context['model_identity'], implementation_id=context['model_identity'],
                artifact_id=digest, training_data_id=audit.fit_source_sha256,
                feature_id=json_hash(context['feature_identity']), prediction_data_id=frame_hash(
                    dataset.set_index(['date', 'symbol']).loc[pd.MultiIndex.from_tuples(
                        [(pd.Timestamp(date), symbol) for date, symbol in keys]), protocol['features']].reset_index()),
                training_cutoff=str(pd.Timestamp(context['selection_label_exit']).date()),
                training_completed_at=model.training_result_.training_completed_at, artifact_available_at=None,
                max_label_exit=str(pd.Timestamp(context['max_label_exit']).date()), role='inference',
                score_semantics='RAW_RET5_ranking_score_not_expected_return', qualification=REUSE,
                experiment_id='p20-05-maintenance', window_id='original-fold-0',
                selection_used=context['selection_used'],
                selection_label_exit=str(pd.Timestamp(context['selection_label_exit']).date()))
            inference = dict(schema_version=1, model_spec=spec, input_sha256=dict(data=data_hash),
                calendar=calendars, target_keys=keys, decision_times=[period + 'T16:00:00Z'] * len(keys),
                replay_available_at=period + 'T16:00:00Z', provenance=provenance)
            write(inputs / f'{kind}-infer-{cycle}.json', inference)
            snapshot = dict(available_at=now.isoformat(), knowledge_cutoff=period + 'T16:00:00Z',
                training_cutoff=train_definition['decision_cutoff'],
                train=dict(inputs=dict(definition=f'{kind}-train-definition.json', checkpoint=f'{kind}.npz',
                                       training=f'{kind}-training.json')),
                infer=dict(inputs=dict(definition=f'{kind}-infer-{cycle}.json', data='data.parquet')),
                model_valid_until=expires_model, prediction_valid_until=expires_prediction,
                freeze=dict(model_name=kind, params=selected['parameters'], feature_names=protocol['features'],
                    target='RAW_RET5', training_asof=str(pd.Timestamp(model.training_result_.decision_cutoff).date()),
                    mature_label_boundary=str(pd.Timestamp(context['mature_label_boundary']).date()),
                    training_window=[str(fold.train_start.date()), str(fold.train_end.date())],
                    validation_window=[str(fold.validation_start.date()), str(fold.validation_end.date())],
                    max_label_exit_date=str(fold.train_max_exit_date.date()),
                    validation_max_label_exit_date=str(fold.validation_max_exit_date.date()),
                    training_rows=int(fold.train_rows), seed=7, universe_version=json_hash(sorted(dataset.symbol.unique()))))
            snapshot_path = inputs / f'{kind}-snapshot-{cycle}.json'
            write(snapshot_path, snapshot)
            snapshots[period] = str(snapshot_path)
        models[kind] = dict(snapshots=snapshots, resources=dict(cpu=1, memory_mb=2048))
    # One bounded real-data Ridge fit per explicitly different training window.
    train_dates = sorted(dataset.loc[dataset.date.ge('2016-01-01')].date.unique())
    ridge_snapshots = {}
    ridge_spec = dict(model_id='ridge', implementation_version='training-v1', parameters=dict(alpha=1.),
                      features=[asdict(FeatureRef.legacy(name)) for name in protocol['features']],
                      seed=7, threads=1, profile_id='research_v2')
    for cycle, period in enumerate(targets):
        train = dataset.loc[dataset.date.isin(train_dates[:20 + cycle])].dropna(subset=['RAW_RET5'])
        max_exit = pd.Timestamp(train.exit_date.max())
        cutoff = calendar[calendar > max_exit][0]
        definition = dict(schema_version=1, model_spec=ridge_spec, input_sha256=dict(data=data_hash),
            calendar=calendars, train_keys=[[str(row.date.date()), row.symbol] for row in train.itertuples()],
            validation_keys=[], decision_cutoff=str(cutoff.date()), mature_label_boundary=str(max_exit.date()),
            label_column='RAW_RET5', label_exit_column='exit_date')
        write(inputs / f'ridge-train-{cycle}.json', definition)
        sample = json.loads((inputs / f'mlp-infer-{cycle}.json').read_text())
        sample['model_spec'] = ridge_spec
        sample['provenance'].update(model_id='ridge-maintenance', implementation_id='training-v1',
            training_cutoff=str(cutoff.date()), max_label_exit=str(max_exit.date()),
            selection_used=False, selection_label_exit=None, window_id=f'ridge-{cycle}')
        write(inputs / f'ridge-infer-{cycle}.json', sample)
        snapshot = dict(available_at=now.isoformat(), knowledge_cutoff=period + 'T16:00:00Z',
            training_cutoff=definition['decision_cutoff'],
            train=dict(inputs=dict(definition=f'ridge-train-{cycle}.json', data='data.parquet')),
            infer=dict(inputs=dict(definition=f'ridge-infer-{cycle}.json', data='data.parquet')),
            model_valid_until=expires_model, prediction_valid_until=expires_prediction,
            freeze=dict(model_name='ridge', params=dict(alpha=1.), feature_names=protocol['features'],
                target='RAW_RET5', training_asof=str(cutoff.date()),
                training_window=[str(train.date.min().date()), str(train.date.max().date())],
                max_label_exit_date=str(max_exit.date()), mature_label_boundary=str(max_exit.date()),
                training_rows=len(train), seed=7, universe_version=json_hash(sorted(dataset.symbol.unique()))))
        path = inputs / f'ridge-snapshot-{cycle}.json'
        write(path, snapshot)
        ridge_snapshots[period] = str(path)
    models['ridge'] = dict(snapshots=ridge_snapshots, resources=dict(cpu=1, memory_mb=1024))
    universes = {period: [[period, symbol] for symbol in sorted(dataset.symbol.unique())] for period in targets}
    config = dict(id='p20-05-real-maintenance', version='1', start=targets[0] + 'T00:00:00Z', commit=commit,
        periods=[dict(period=period, due_at=period + 'T17:00:00Z', knowledge_cutoff=period + 'T16:00:00Z') for period in targets],
        models=models, node_resources=dict(cpu=1, memory_mb=256), retry=dict(attempts=3, backoff_seconds=1),
        timeout_seconds=300, ensembles={}, consumers={}, publication_root=str(output / 'published'))
    for method in ('score', 'zscore', 'rank'):
        name = 'fusion_' + method
        config['ensembles'][name] = dict(definition=dict(name=name, version='1',
            members=[dict(member_id=kind, weight=1 / 3, direction=1) for kind in models], method=method,
            minimum_members=3, minimum_security_coverage=1., minimum_cross_section=5, missing_policy='strict'),
            universes=universes, resources=dict(cpu=1, memory_mb=1024))
    for name, top_k in (('consumer_a', 3), ('consumer_b', 5)):
        config['consumers'][name] = dict(kind='ensemble_targets', source='fusion_rank', root=str(output / name),
            periods={period: dict(signal_dates=[period], decisions=[dict(date=period, decision_at=period + 'T17:00:00Z')],
                rolling_definition=dict(mode='historical_replay'),
                expected_universe=[dict(date=date, symbol=symbol) for date, symbol in universes[period]],
                top_k=top_k, rebalance_every=1, minimum_cross_section=5) for period in targets})
    write(output / 'configuration.json', config)
    write(output / 'source-evidence.json', dict(dataset_hash=original['dataset_hash'], models=originals))


def tick(output, interrupt):
    config = json.loads((output / 'configuration.json').read_text())
    registry = Registry()
    consumers = {name: PeriodTargetsConsumer(value) for name, value in config['consumers'].items()}
    register(registry, consumers=consumers, publication_root=config['publication_root'])
    if interrupt:
        delegate = registry.handlers['model_freeze', '1']
        class InterruptedFreeze:
            prepare = delegate.prepare
            recover = delegate.recover
            def execute(self, work, directory, operation):
                result = delegate.execute(work, directory, operation)
                write(output / 'interrupted.json', dict(operation=operation, receipt=result))
                os._exit(77)
        registry.handlers['model_freeze', '1'] = InterruptedFreeze()
    store = MaintenanceStore(output / 'maintenance.sqlite')
    coordinator = Coordinator(store, registry, output / 'jobs', cpu=4, memory_mb=8192, workers=4)
    started = time.perf_counter()
    snapshot = coordinator.tick(build_contract(config))
    report = dict(elapsed_seconds=time.perf_counter() - started, snapshot=snapshot)
    write(output / ('repeated-tick.json' if (output / 'tick.json').exists() else 'tick.json'), report)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--study', type=Path)
    parser.add_argument('--candidate', type=Path)
    parser.add_argument('--source', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--commit')
    parser.add_argument('--action', choices=('prepare', 'interrupt', 'tick', 'summarize'), required=True)
    args = parser.parse_args()
    if args.action == 'prepare':
        prepare(args.study, args.candidate, args.source, args.output, args.commit)
    elif args.action in ('interrupt', 'tick'):
        tick(args.output, args.action == 'interrupt')
    else:
        summarize(args.output)


def summarize(output):
    from factorlab.forward.model_bundle import load_model_bundle
    from factorlab.dataset.sampling import HistorySampler
    from factorlab.models.factory import DEFAULT_CATALOG, FeatureRef, ModelSpec
    store = MaintenanceStore(output / 'maintenance.sqlite').snapshot()
    failures = [(node['name'], node['state'], node['reason']) for node in store['nodes'] if node['state'] != 'SUCCEEDED']
    if failures:
        raise ValueError(failures)
    dataset = pd.read_parquet(output / 'inputs/data.parquet')
    calendar = pd.DatetimeIndex(sorted(dataset.date.unique()))
    checks = {}
    for kind in ('mlp', 'gru'):
        frozen = pd.read_parquet(output / f'inputs/{kind}-expected.parquet')
        rows = [json.loads(job['receipt']) for job in store['jobs'] if job['handler'] == 'model_freeze'
                and json.loads(job['work'])['parameters']['freeze']['model_name'] == kind]
        if len(rows) != 1:
            raise ValueError('Original checkpoint freeze must be shared across both cycles')
        model = load_model_bundle(rows[0]['bundle_path']).model
        spec = json.loads((output / f'inputs/{kind}-training.json').read_text())['model_spec']
        raw = dict(spec)
        raw['features'] = tuple(FeatureRef(**ref) for ref in raw['features'])
        model_spec = ModelSpec(**raw)
        requirement = DEFAULT_CATALOG.resolve(kind, 'neural-v1').requirements(model_spec)
        keys = pd.MultiIndex.from_frame(frozen[['date', 'symbol']])
        if kind == 'gru':
            X = HistorySampler(dataset, calendar=calendar, requirement=requirement).sample(keys, role='inference')
        else:
            X = dataset.set_index(['date', 'symbol']).loc[keys, requirement.ordered_columns]
        actual = model.predict(X).to_numpy()
        np.testing.assert_allclose(actual, frozen.score, rtol=1e-5, atol=1e-7)
        checks[kind] = dict(rows=len(frozen), maximum_absolute_error=float(np.max(np.abs(actual - frozen.score))),
                            bundle_id=rows[0]['bundle_id'], checkpoint_id=rows[0]['training']['checkpoint_sha256'])
    runner_reports = [json.loads(path.read_text()) for path in (output / 'jobs').glob('*/attempt-*/*/report.json')]
    summary = dict(qualification='HISTORICAL_REUSE_PSEUDO_OOS_ENGINEERING_ONLY',
        cycles=len(store['occurrences']), abrupt_exit=json.loads((output / 'interrupted.json').read_text()),
        reload=checks, job_counts={handler: sum(job['handler'] == handler for job in store['jobs'])
                                 for handler in sorted({job['handler'] for job in store['jobs']})},
        tick_seconds=json.loads((output / 'tick.json').read_text())['elapsed_seconds'],
        repeated_tick_seconds=json.loads((output / 'repeated-tick.json').read_text())['elapsed_seconds'],
        artifact_bytes=sum(path.stat().st_size for path in output.rglob('*') if path.is_file()),
        runner_reports=runner_reports)
    write(output / 'summary.json', summary)
    print(encode(summary))


if __name__ == '__main__':
    main()
