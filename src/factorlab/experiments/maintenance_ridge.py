"""Monthly frozen-input maintenance consumer for the original V179/V182 pair."""
from hashlib import sha256
import json
from pathlib import Path

import pandas as pd

from factorlab.cross_market.calendar import us_calendar
from factorlab.experiments.maintenance import NotReady, Work, encode, instant
from factorlab.experiments.maintenance_research import ResearchHandler
from factorlab.experiments.research_tasks import input_path
from factorlab.experiments.ridge_workloads import RIDGE_INPUTS


def monthly_calendar(trigger, start, now):
    periods = []
    for month in pd.period_range(pd.Timestamp(start).tz_localize(None), pd.Timestamp(now).tz_localize(None), freq='M'):
        first = month.start_time
        schedule = us_calendar(first, first + pd.Timedelta(days=45)).schedule
        d0 = schedule.index[0]
        next_week = d0 + pd.Timedelta(days=7 - d0.weekday())
        deadline = schedule.loc[schedule.index >= next_week, 'open'].iloc[0]
        due = schedule.loc[d0, 'close']
        if instant(due.to_pydatetime()) <= now:
            periods.append(dict(period=str(month), due_at=due.isoformat(),
                                knowledge_cutoff=due.isoformat(), deadline=deadline.isoformat(),
                                session=str(d0.date())))
    return periods


class SnapshotHandler:
    def prepare(self, context):
        config = context['configuration']
        source = context.get('dependencies', {}).get('acquire', {}).get('snapshot_path')
        if source is None:
            source = config.get('snapshots', {}).get(context['period'])
        if source is None and config.get('snapshot_root'):
            source = str(Path(config['snapshot_root']) / context['period'] / 'snapshot.json')
        if source is None or not Path(source).is_file():
            raise NotReady('Monthly frozen snapshot has not arrived')
        source = Path(source).resolve()
        snapshot = json.loads(source.read_text(encoding='utf-8'))
        if snapshot['benchmark_series'] != '^SP500TR' or set(snapshot['inputs']) != RIDGE_INPUTS:
            raise ValueError('Snapshot requires eight original symbols and ^SP500TR')
        available = instant(snapshot['available_at'])
        cutoff = instant(snapshot['knowledge_cutoff'])
        if available < instant(context['due_at']) or cutoff < instant(context['knowledge_cutoff']):
            raise NotReady('Snapshot predates completed first monthly session')
        if available > instant(context['now']) or cutoff > available:
            raise NotReady('Snapshot knowledge vintage is not available')
        if available >= instant(context['deadline']):
            raise ValueError('Snapshot arrived after monthly effective boundary')
        hashes = {}
        for name, relative in snapshot['inputs'].items():
            path = input_path(source.parent, relative)
            frame = pd.read_parquet(path)
            session = pd.Timestamp(context['session'])
            if session not in frame.index or pd.isna(frame.loc[session, 'close']):
                raise NotReady('First monthly close missing for ' + name)
            cutoff_day = pd.Timestamp(cutoff).tz_convert('America/New_York').tz_localize(None).normalize()
            if (frame.index > cutoff_day).any():
                raise ValueError('Snapshot contains rows after declared knowledge cutoff')
            hashes[relative] = sha256(path.read_bytes()).hexdigest()
        return Work(inputs=hashes, parameters=dict(period=context['period'], snapshot=snapshot),
                    payload=dict(input_root=str(source.parent), snapshot=snapshot))

    def recover(self, work, directory, operation):
        path = directory / 'snapshot.json'
        if path.exists():
            return json.loads(path.read_text(encoding='utf-8'))
        return None

    def execute(self, work, directory, operation):
        from shutil import copyfile
        source = Path(work.payload['input_root'])
        for relative, digest in work.inputs.items():
            path = input_path(source, relative)
            if sha256(path.read_bytes()).hexdigest() != digest:
                raise ValueError('Snapshot input changed: ' + relative)
            target = directory / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            copyfile(path, target)
        receipt = dict(input_root=str(directory.resolve()), inputs=work.inputs,
                       snapshot=work.payload['snapshot'])
        (directory / 'snapshot.json').write_text(encode(receipt), encoding='utf-8')
        return receipt


def prepare_research(context):
    config = context['configuration']
    frozen = context['dependencies']['freeze']
    snapshot = frozen['snapshot']
    parameters = dict(target_month=context['period'], generated_at=context['now'],
                      end=context['session'], omit_sndk=False)
    if config.get('consumer_kind') == 'signal':
        parameters['target_month_only'] = True
        parameters['source_identity'] = snapshot['source_identity']
        parameters['input_identity'] = snapshot['input_identity']
        parameters['data_revisions'] = snapshot['revisions']
    task = dict(id='train', entry='v179_v182_ridge', parameters=parameters,
                inputs=snapshot['inputs'], device='cpu', memory_budget_mb=config.get('memory_mb', 4096),
                gpu_memory_limit_mb=None, timeout_seconds=config.get('timeout_seconds', 1800),
                outputs=['ridge_artifact.json', 'report.json'])
    manifest = dict(schema_version=1, commit=config['commit'], timeout_seconds=task['timeout_seconds'],
                    budget_cu=0, tasks=[task])
    return Work(inputs=frozen['inputs'], parameters=dict(commit=config['commit'], **parameters),
                payload=dict(manifest=manifest, input_root=frozen['input_root']))


class PackageHandler:
    def prepare(self, context):
        params = dict(context['node']['parameters'])
        baseline = params.get('baselines', {}).get(context['period'], {})
        baseline_path = Path(baseline.get('artifact_path', context['configuration']['baseline_artifact_path'])).resolve()
        artifact = context['dependencies']['train']['artifacts']['train/ridge_artifact.json']
        params.pop('baselines', None)
        return Work(inputs=dict(artifact=artifact['sha256'], baseline=sha256(baseline_path.read_bytes()).hexdigest()),
                    parameters={**params, 'commit': context['configuration']['commit'],
                                'expected_active': baseline.get('expected_active', params.get('expected_active'))},
                    payload=dict(artifact=artifact, baseline_path=str(baseline_path),
                                 releases=context['configuration']['releases']))

    def recover(self, work, directory, operation):
        path = directory / 'receipt.json'
        return json.loads(path.read_text(encoding='utf-8')) if path.exists() else None

    def execute(self, work, directory, operation):
        from factorlab.strategies.v179_v182_runtime import build_v179_package, build_v182_package
        path = Path(work.payload['artifact']['path'])
        if sha256(path.read_bytes()).hexdigest() != work.inputs['artifact']:
            raise ValueError('Frozen Ridge artifact changed')
        artifact = json.loads(path.read_text(encoding='utf-8'))
        if artifact['omit_sndk']:
            raise ValueError('Monthly pair requires all eight original symbols')
        baseline_path = Path(work.payload['baseline_path'])
        if sha256(baseline_path.read_bytes()).hexdigest() != work.inputs['baseline']:
            raise ValueError('Baseline Ridge artifact changed')
        baseline = json.loads(baseline_path.read_text(encoding='utf-8'))
        from factorlab.strategies.qlib_blend_ridge import verify_ridge_artifact_compatibility
        verify_ridge_artifact_compatibility(baseline, artifact)
        params = work.parameters
        destination = directory / 'package.zip'
        builder = build_v179_package if params['strategy'] == 'v179' else build_v182_package
        manifest = builder(account_id=params['account_id'], capital=params['capital'],
                           model_artifact=artifact, code_commit=params['commit'], destination=destination,
                           omit_sndk=False, migration='artifact_refresh',
                           evidence=dict(offline_training=True, benchmark_series='^SP500TR',
                                         covered_end=artifact['covered_end']))
        from factorlab.strategies.package import install_package
        installed, manifest = install_package(destination, Path(work.payload['releases']))
        receipt = dict(package_path=str(installed.resolve()), archive_path=str(destination.resolve()),
                       package_id=manifest['package_id'])
        (directory / 'receipt.json').write_text(encode(receipt), encoding='utf-8')
        return receipt


class SignalPackageHandler:
    """Artifact-only consumer of an installed portfolio release and monthly training."""
    def prepare(self, context):
        from factorlab.strategies.package import load_package
        parameters = dict(context['node']['parameters'])
        config = context['configuration']
        if parameters.get('follow_active', False):
            from factorlab.experiments.maintenance_owner import SSHOwner
            active = SSHOwner(config['owner'])('snapshot', dict(
                database=config['owner']['database'], instance_id=parameters['instance_id']))['active']
            if active is None:
                raise NotReady('Signal model refresh requires an active baseline')
            baseline = Path(config['releases']) / active
        else:
            baseline = Path(parameters['baseline_release']).resolve()
        manifest = load_package(baseline)
        artifact = context['dependencies']['train']['artifacts']['train/ridge_artifact.json']
        return Work(inputs=dict(baseline=manifest['package_id'], artifact=artifact['sha256']),
                    parameters=dict(commit=context['configuration']['commit']),
                    payload=dict(baseline=str(baseline), artifact=artifact,
                                 releases=context['configuration']['releases']))

    def recover(self, work, directory, operation):
        path = directory / 'receipt.json'
        return json.loads(path.read_text(encoding='utf-8')) if path.exists() else None

    def execute(self, work, directory, operation):
        from factorlab.strategies.package import (
            load_package_sources, verify_packaged_model_artifact, install_package,
        )
        from factorlab.strategies.qlib_blend_ridge import append_monthly_ridge_artifact
        from factorlab.strategies.signal_package import build_signal_model_refresh
        manifest, sources = load_package_sources(work.payload['baseline'])
        if manifest['package_id'] != work.inputs['baseline']:
            raise ValueError('Portfolio baseline changed')
        baseline = verify_packaged_model_artifact(manifest, sources)
        path = Path(work.payload['artifact']['path'])
        if sha256(path.read_bytes()).hexdigest() != work.inputs['artifact']:
            raise ValueError('Frozen Ridge artifact changed')
        monthly = json.loads(path.read_text(encoding='utf-8'))
        artifact = append_monthly_ridge_artifact(baseline, monthly, provenance=dict(
            baseline_artifact=baseline['artifact_sha256'], monthly_artifact=monthly['artifact_sha256'],
            monthly_provenance=monthly['provenance']))
        destination = directory / 'package.zip'
        build_signal_model_refresh(baseline_release=work.payload['baseline'], model_artifact=artifact,
                                   code_commit=work.parameters['commit'], destination=destination)
        installed, refreshed = install_package(destination, work.payload['releases'])
        receipt = dict(package_path=str(installed.resolve()), archive_path=str(destination.resolve()),
                       package_id=refreshed['package_id'], expected_active=work.inputs['baseline'])
        (directory / 'receipt.json').write_text(encode(receipt), encoding='utf-8')
        return receipt


class PeriodDeploymentHandler:
    def __init__(self, delegate):
        self.delegate = delegate

    def prepare(self, context):
        params = dict(context['node']['parameters'])
        baseline = params.pop('baselines', {}).get(context['period'], {})
        if baseline.get('expected_active'):
            params['expected_active'] = baseline['expected_active']
        package = context['dependencies'][params['dependency']]
        if 'expected_active' in package:
            if params.get('expected_active', package['expected_active']) != package['expected_active']:
                raise ValueError('Deployment baseline differs from packaged model baseline')
            params['expected_active'] = package['expected_active']
        return self.delegate.prepare(dict(context, node=dict(context['node'], parameters=params)))

    def execute(self, work, directory, operation):
        return self.delegate.execute(work, directory, operation)

    def recover(self, work, directory, operation):
        return self.delegate.recover(work, directory, operation)


def register(registry, *, dispatch=None, deployment=None):
    from factorlab.experiments.maintenance_ridge_data import YahooSnapshotHandler
    from factorlab.experiments.maintenance_signal_data import ActualSnapshotHandler
    registry.register('ridge_yahoo_snapshot', '1', YahooSnapshotHandler())
    registry.register('ridge_actual_snapshot', '1', ActualSnapshotHandler())
    registry.calendar('v179_v182_monthly', monthly_calendar)
    registry.register('ridge_snapshot', '1', SnapshotHandler())
    registry.register('ridge_train', '1', ResearchHandler(prepare_research, dispatch=dispatch))
    registry.register('ridge_package', '1', PackageHandler())
    registry.register('ridge_signal_package', '1', SignalPackageHandler())
    if deployment is not None:
        registry.register('ridge_deployment', '1', PeriodDeploymentHandler(deployment))


def provider(registry, configuration):
    from factorlab.experiments.maintenance_owner import RemoteRefreshHandler
    register(registry, deployment=RemoteRefreshHandler(configuration['owner']))
    return build_contract(configuration)


def build_contract(config):
    def node(name, handler, dependencies, parameters=None):
        return dict(id=name, handler=handler, version='1', depends_on=dependencies,
                    parameters=parameters or {}, resources=dict(cpu=1, memory_mb=config.get('memory_mb', 4096)),
                    retry=dict(attempts=3, backoff_seconds=60))
    yahoo_acquisition = bool(config.get('research_history_root'))
    actual_acquisition = bool(config.get('actual_history_root'))
    if yahoo_acquisition and actual_acquisition:
        raise ValueError('A maintenance history must have one source identity')
    acquisition = yahoo_acquisition or actual_acquisition
    nodes = ([node('acquire', 'ridge_actual_snapshot' if actual_acquisition else 'ridge_yahoo_snapshot', [])]
             if acquisition else [])
    nodes.extend([node('freeze', 'ridge_snapshot', ['acquire'] if acquisition else []),
                  node('train', 'ridge_train', ['freeze'])])
    for entry in nodes:
        entry['artifacts'] = [dict(kind='model' if entry['id'] == 'train' else 'dataset', schema_version=1,
                                   validity=dict(period='occurrence'), effective_from='first_month_session',
                                   expires='first_next_month_signal', compatibility='append_only_history')]
    consumers = config['consumers']
    consumer_kind = config.get('consumer_kind', 'v179_v182')
    if consumer_kind == 'v179_v182':
        if {consumer['strategy'] for consumer in consumers} != {'v179', 'v182'} or len(consumers) != 2:
            raise ValueError('Exactly the V179 and V182 consumers are required')
    elif consumer_kind == 'signal':
        names = [consumer['strategy'] for consumer in consumers]
        if not names or len(set(names)) != len(names):
            raise ValueError('Distinct signal consumers are required')
        if yahoo_acquisition:
            raise ValueError('Signal consumers require same-source acquisition, not frozen Yahoo history')
    else:
        raise ValueError('Unsupported Ridge consumer kind')
    for consumer in consumers:
        package = consumer['strategy'] + '_package'
        package_node = node(package, 'ridge_signal_package' if consumer_kind == 'signal' else 'ridge_package', ['train'], consumer)
        package_node['artifacts'] = [dict(kind='strategy_package', schema_version=1,
                                         validity=dict(period='occurrence'), effective_from='first_month_session',
                                         expires='first_next_month_signal', compatibility='artifact_refresh')]
        nodes.append(package_node)
        nodes.append(node(consumer['strategy'] + '_deploy', config.get('deployment_handler', 'ridge_deployment'),
                          [package], dict(dependency=package, instance_id=consumer['instance_id'],
                                          baselines=consumer.get('baselines', {}),
                                          **({'expected_active': consumer['expected_active']} if consumer.get('expected_active') else {}))))
    return dict(schema_version=1, id=config['id'], version='1', configuration=config,
                trigger=dict(kind='calendar', calendar='v179_v182_monthly', start=config['start']), nodes=nodes)
