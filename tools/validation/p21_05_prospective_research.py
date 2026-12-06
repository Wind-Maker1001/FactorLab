"""Bounded historical Ridge artifact reuse through the maintenance coordinator."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import time

import pandas as pd
import psutil

from factorlab.dataset.identity import file_hash
from factorlab.experiments.maintenance import Coordinator, MaintenanceStore, Registry, encode
from factorlab.models.receipts import REUSE


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def write(path, value):
    Path(path).write_text(encode(value), encoding='utf-8')


def prepare(source, output, protocol, commit):
    """Reuse two original training results and their exact prediction inputs."""
    source, output = Path(source), Path(output)
    original = read(source / 'configuration.json')
    periods = original['periods'][:2]
    if len(periods) != 2:
        raise ValueError('Two original historical periods are required')
    output.mkdir(parents=True, exist_ok=False)
    inputs = output / 'inputs'
    inputs.mkdir()
    shutil.copy2(source / 'inputs/data.parquet', inputs / 'data.parquet')
    protocol_manifest = read(protocol)
    protocol_paths = {}
    for row in periods:
        period = row['period']
        source_protocol = (Path(protocol).parent / protocol_manifest['contracts'][period]
                           if 'contracts' in protocol_manifest else Path(protocol))
        destination = inputs / f'protocol-{period}.json'
        shutil.copy2(source_protocol, destination)
        protocol_paths[period] = str(destination.resolve())
    data = pd.read_parquet(inputs / 'data.parquet')
    calendar = [str(pd.Timestamp(value).date()) for value in sorted(data.date.unique())]
    now = datetime.now(timezone.utc)
    snapshots, labels, origins = {}, {}, []
    for cycle, row in enumerate(periods):
        period = row['period']
        snapshot = read(source / f'inputs/ridge-snapshot-{cycle}.json')
        submissions = list(source.glob(f'jobs/*/submission/ridge-train-{cycle}.json'))
        if len(submissions) != 1:
            raise ValueError('Original Ridge training submission must be unique')
        job = submissions[0].parent.parent
        training_root = job / 'attempt-000001/train'
        training = read(training_root / 'training.json')
        for filename in ('training.json', 'checkpoint.npz'):
            shutil.copy2(training_root / filename, inputs / f'ridge-{cycle}-{filename}')
        definition = read(source / f'inputs/ridge-train-{cycle}.json')
        if training['model_spec'] != definition['model_spec']:
            raise ValueError('Original training evidence differs from declared specification')
        write(inputs / f'ridge-train-{cycle}.json', definition)
        inference = read(source / f'inputs/ridge-infer-{cycle}.json')
        inference['provenance']['qualification'] = REUSE
        inference['provenance']['artifact_id'] = training['checkpoint_sha256']
        inference['input_sha256']['data'] = file_hash(inputs / 'data.parquet')
        write(inputs / f'ridge-infer-{cycle}.json', inference)
        snapshot['available_at'] = now.isoformat()
        frozen_observation = read(protocol_paths[period])
        snapshot['model_valid_until'] = frozen_observation['model_valid_until']
        snapshot['prediction_valid_until'] = frozen_observation['prediction_valid_until']
        snapshot['train']['inputs'] = dict(definition=f'ridge-train-{cycle}.json',
            checkpoint=f'ridge-{cycle}-checkpoint.npz', training=f'ridge-{cycle}-training.json')
        write(inputs / f'ridge-snapshot-{cycle}.json', snapshot)
        snapshots[period] = str((inputs / f'ridge-snapshot-{cycle}.json').resolve())
        keys = pd.MultiIndex.from_tuples([(pd.Timestamp(date), symbol)
            for date, symbol in inference['target_keys']], names=['date', 'symbol'])
        target = data.set_index(['date', 'symbol']).loc[keys, ['RAW_RET5', 'exit_date']].reset_index()
        target = target.rename(columns={'RAW_RET5': 'label', 'exit_date': 'label_exit'})
        # Explicit simulated Shanghai close; this is not actual historical availability.
        target['label_exit'] = (pd.to_datetime(target['label_exit']).dt.tz_localize('Asia/Shanghai')
                                + pd.Timedelta(hours=15)).dt.tz_convert('UTC')
        target['available_at'] = now + timedelta(hours=1)
        path = inputs / f'labels-{cycle}.parquet'
        target.to_parquet(path, index=False)
        labels[period] = str(path.resolve())
        origins.append(dict(period=period, original_job=str(job.resolve()),
            checkpoint_sha256=training['checkpoint_sha256'], training_reused=True,
            label_available_at=target.available_at.max().isoformat()))
    config = dict(id='p21-05-historical-ridge-reuse', version='1', start=original['start'],
        commit=commit, periods=periods, models=dict(ridge=dict(snapshots=snapshots,
        resources=dict(cpu=1, memory_mb=1024))), node_resources=dict(cpu=1, memory_mb=256),
        retry=dict(attempts=3, backoff_seconds=1), timeout_seconds=300,
        ensembles={}, consumers={}, publication_root=str((output / 'published').resolve()),
        observation=dict(ridge=dict(protocol_path=protocol_paths, labels=labels,
            evaluation=dict(calendar=[row['period'] for row in periods], expected_assets=sorted(data.symbol.unique().tolist()),
                window_days=1, min_assets=5, horizon_days=5, clock='REPLAY'))))
    write(output / 'configuration.json', config)
    write(output / 'source-evidence.json', dict(qualification=REUSE, mode='HISTORICAL_REUSE',
        source=str(source.resolve()), data_sha256=file_hash(inputs / 'data.parquet'), origins=origins,
        label_availability_clock='ENGINEERING_SIMULATION_NOT_PROSPECTIVE',
        immature_tick_at=now.isoformat(), mature_tick_at=(now + timedelta(hours=2)).isoformat(),
        natural_cycle_status='pending'))


def process_metrics(process):
    cpu = process.cpu_times()
    memory = process.memory_info()
    return dict(cpu_seconds=cpu.user + cpu.system,
        peak_rss_bytes=getattr(memory, 'peak_wset', memory.rss))


def tick(output, *, interrupt=False, interrupt_handler='model_publish', now=None, report='tick'):
    from factorlab.experiments.maintenance_prospective import build_contract, register
    output = Path(output)
    config = read(output / 'configuration.json')
    registry = Registry()
    register(registry, publication_root=config['publication_root'])
    if interrupt:
        delegate = registry.handlers[interrupt_handler, '1']

        class InterruptedFreeze:
            prepare = delegate.prepare
            recover = delegate.recover

            def execute(self, work, directory, operation):
                receipt = delegate.execute(work, directory, operation)
                filename = 'interrupted.json' if interrupt_handler == 'model_publish' else 'interrupted-evaluation.json'
                write(output / filename, dict(operation=operation, receipt=receipt))
                os._exit(77)

        registry.handlers[interrupt_handler, '1'] = InterruptedFreeze()
    store = MaintenanceStore(output / 'maintenance.sqlite')
    coordinator = Coordinator(store, registry, output / 'jobs', cpu=2, memory_mb=4096, workers=1)
    process = psutil.Process()
    before = process_metrics(process)
    started = time.perf_counter()
    snapshot = coordinator.tick(build_contract(config), now=now)
    after = process_metrics(process)
    result = dict(wall_seconds=time.perf_counter() - started,
        cpu_seconds=after['cpu_seconds'] - before['cpu_seconds'],
        peak_rss_bytes=after['peak_rss_bytes'], peak_scope='coordinator_process', snapshot=snapshot)
    write(output / f'{report}.json', result)
    return result


def summarize(output):
    output = Path(output)
    snapshot = MaintenanceStore(output / 'maintenance.sqlite').snapshot()
    jobs = snapshot['jobs']
    train = [read_value(job['receipt']) for job in jobs
        if job['handler'] == 'model_train' and job.get('receipt')]
    if not train or not all(receipt.get('reused_checkpoint') for receipt in train):
        raise ValueError('Historical acceptance requires original checkpoint reuse without fitting')
    failed = [node for node in snapshot['nodes'] if node['state'] == 'FAILED']
    if failed:
        raise ValueError(failed)
    immature = read(output / 'immature-tick.json')
    immature_nodes = [node for node in immature['snapshot']['nodes'] if node['name'] == 'ridge_evaluate']
    if len(immature_nodes) != 2 or any(node['state'] == 'SUCCEEDED' for node in immature_nodes):
        raise ValueError('Both historical periods must remain unevaluated before label availability')
    mature_nodes = [node for node in snapshot['nodes'] if node['name'] == 'ridge_evaluate']
    if len(mature_nodes) != 2 or any(node['state'] != 'SUCCEEDED' for node in mature_nodes):
        raise ValueError('Both historical periods require mature evaluation')
    repeated = read(output / 'repeated-tick.json')
    baseline = read(output / 'tick.json')
    if len(repeated['snapshot']['jobs']) != len(baseline['snapshot']['jobs']):
        raise ValueError('Repeated tick created additional operations')
    report = dict(mode='HISTORICAL_REUSE', qualification=REUSE,
        natural_cycle_status='pending', checkpoint_reuse=True,
        recovered_operation=read(output / 'interrupted.json')['operation'],
        states=[dict(name=node['name'], state=node['state'], reason=node['reason'])
            for node in snapshot['nodes']], repeated_tick=dict(
            wall_seconds=repeated['wall_seconds'], cpu_seconds=repeated['cpu_seconds'],
            peak_rss_bytes=repeated['peak_rss_bytes'], new_operations=0))
    write(output / 'summary.json', report)
    return report


def read_value(value):
    return json.loads(value) if isinstance(value, str) else value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--action', required=True, choices=('prepare', 'interrupt', 'tick', 'summarize'))
    parser.add_argument('--source', type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--protocol', type=Path)
    parser.add_argument('--commit')
    parser.add_argument('--now')
    parser.add_argument('--report', default='tick')
    parser.add_argument('--interrupt-handler', default='model_publish',
                        choices=('model_publish', 'prospective_mature'))
    args = parser.parse_args()
    if args.action == 'prepare':
        if not all((args.source, args.protocol, args.commit)):
            parser.error('prepare requires --source, --protocol and --commit')
        prepare(args.source, args.output, args.protocol, args.commit)
    elif args.action == 'summarize':
        print(encode(summarize(args.output)))
    else:
        tick(args.output, interrupt=args.action == 'interrupt', interrupt_handler=args.interrupt_handler,
             now=args.now, report=args.report)


if __name__ == '__main__':
    main()
