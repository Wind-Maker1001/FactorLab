import json
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

import pandas as pd
import pytest

from factorlab.experiments.maintenance import NotReady
from factorlab.experiments.maintenance_ridge import (
    SnapshotHandler, monthly_calendar, prepare_research, build_contract,
)
from factorlab.experiments.ridge_workloads import RIDGE_INPUTS


def test_january_2027_holiday_calendar():
    periods = monthly_calendar({}, datetime(2027, 1, 1, tzinfo=timezone.utc),
                               datetime(2027, 1, 5, tzinfo=timezone.utc))
    assert periods == [dict(period='2027-01', session='2027-01-04',
                            due_at='2027-01-04T21:00:00+00:00',
                            knowledge_cutoff='2027-01-04T21:00:00+00:00',
                            deadline='2027-01-11T14:30:00+00:00')]


def test_snapshot_freeze_and_train_identity(tmp_path):
    source = tmp_path / 'source'
    source.mkdir()
    inputs = {name: ('benchmark' if name == '^SP500TR' else name) + '.parquet' for name in RIDGE_INPUTS}
    for relative in inputs.values():
        pd.DataFrame({'close': [100.]}, index=pd.to_datetime(['2027-01-04'])).to_parquet(source / relative)
    snapshot = dict(inputs=inputs, available_at='2027-01-04T21:01:00Z',
                    knowledge_cutoff='2027-01-04T21:00:00Z', benchmark_series='^SP500TR')
    manifest = source / 'manifest.json'
    manifest.write_text(json.dumps(snapshot))
    config = dict(snapshots={'2027-01': str(manifest)}, commit='a' * 40)
    context = dict(configuration=config, period='2027-01', session='2027-01-04',
                   due_at='2027-01-04T21:00:00Z', knowledge_cutoff='2027-01-04T21:00:00Z',
                   now='2027-01-04T21:02:00Z', deadline='2027-01-11T14:30:00Z')
    handler = SnapshotHandler()
    work = handler.prepare(context)
    frozen = tmp_path / 'frozen'
    frozen.mkdir()
    receipt = handler.execute(work, frozen, 'freeze')
    context['dependencies'] = {'freeze': receipt}
    train = prepare_research(context)
    assert train.payload['manifest']['tasks'][0]['parameters'] == dict(
        target_month='2027-01', generated_at=context['now'], end='2027-01-04', omit_sndk=False)
    assert train.inputs == {relative: sha256((frozen / relative).read_bytes()).hexdigest() for relative in inputs.values()}
    pd.DataFrame({'close': [101.]}, index=pd.to_datetime(['2027-01-05'])).to_parquet(source / inputs['AAPL'])
    with pytest.raises(NotReady, match='close missing'):
        handler.prepare(context)
    assert handler.recover(work, frozen, 'freeze') == receipt
    pd.DataFrame({'close': [float('nan')]}, index=pd.to_datetime(['2027-01-04'])).to_parquet(source / inputs['AAPL'])
    with pytest.raises(NotReady, match='close missing'):
        handler.prepare(context)
    pd.DataFrame({'close': [100., 101.]}, index=pd.to_datetime(['2027-01-04', '2027-01-05'])).to_parquet(source / inputs['AAPL'])
    with pytest.raises(ValueError, match='after declared knowledge cutoff'):
        handler.prepare(context)


def test_signal_consumer_reuses_monthly_dag_without_yahoo_history():
    config = dict(id='portfolio-ridge', start='2027-01-01T00:00:00Z', consumer_kind='signal',
                  consumers=[dict(strategy='expanded_dynamic', instance_id='portfolio', baseline_release='release')])
    contract = build_contract(config)
    assert [node['handler'] for node in contract['nodes']] == [
        'ridge_snapshot', 'ridge_train', 'ridge_signal_package', 'ridge_deployment']
    assert contract['trigger']['calendar'] == 'v179_v182_monthly'
    acquired = build_contract(dict(config, actual_history_root='actual-history'))
    assert [node['handler'] for node in acquired['nodes']] == [
        'ridge_actual_snapshot', 'ridge_snapshot', 'ridge_train', 'ridge_signal_package', 'ridge_deployment']
    with pytest.raises(ValueError, match='same-source acquisition'):
        build_contract(dict(config, research_history_root='frozen-yahoo'))


def test_signal_package_follows_activated_monthly_baseline(tmp_path, monkeypatch):
    from factorlab.experiments import maintenance_owner
    from factorlab.experiments.maintenance_ridge import SignalPackageHandler
    from factorlab.strategies import package
    active = ['november-release']
    monkeypatch.setattr(maintenance_owner, 'SSHOwner', lambda configuration:
                        lambda action, message: {'active': active[0]})
    monkeypatch.setattr(package, 'load_package', lambda path: {'package_id': path.name})
    context = dict(configuration=dict(owner={'database': 'owner-db'}, releases=str(tmp_path), commit='a' * 40),
                   node=dict(parameters=dict(follow_active=True, instance_id='signal')),
                   dependencies=dict(train=dict(artifacts={'train/ridge_artifact.json': {'sha256': 'monthly'}})))
    handler = SignalPackageHandler()
    november = handler.prepare(context)
    active[0] = 'december-release'
    december = handler.prepare(context)
    assert november.inputs['baseline'] == 'november-release'
    assert december.inputs['baseline'] == 'december-release'
    assert december.payload['baseline'] == str(tmp_path / 'december-release')


def test_deployment_pins_packaged_baseline():
    from factorlab.experiments.maintenance_ridge import PeriodDeploymentHandler

    class Delegate:
        def prepare(self, context):
            return context['node']['parameters']

    handler = PeriodDeploymentHandler(Delegate())
    context = dict(period='2026-12', node=dict(parameters=dict(dependency='package', instance_id='signal')),
                   dependencies=dict(package=dict(expected_active='frozen-baseline')))
    assert handler.prepare(context)['expected_active'] == 'frozen-baseline'
    context['node']['parameters']['expected_active'] = 'different-baseline'
    with pytest.raises(ValueError, match='differs from packaged model baseline'):
        handler.prepare(context)


def test_registered_training_preserves_actual_input_vintage(tmp_path, monkeypatch):
    from factorlab.experiments import ridge_workloads
    captured = {}

    def train(args, **kwargs):
        captured.update(args.input_provenance)
        return {'target_month': kwargs['target_month']}

    monkeypatch.setattr(ridge_workloads, 'train_and_build', train)
    params = dict(target_month='2026-12', generated_at='2026-12-01T22:00:00Z',
                  target_month_only=True, source_identity='alpaca-iex', input_identity='vintage-a',
                  data_revisions={'AAPL': ['2026-11-30']})
    inputs = {symbol: tmp_path / (symbol + '.parquet') for symbol in RIDGE_INPUTS}
    result = ridge_workloads.run_registered_ridge(params, inputs, tmp_path, 'a' * 40)
    assert result == {'target_month': '2026-12'}
    assert captured == {key: params[key] for key in ('source_identity', 'input_identity', 'data_revisions')}


def test_actual_history_revisions_are_new_vintage():
    from factorlab.experiments.maintenance_signal_data import extend_actual_history
    baseline = pd.DataFrame({'close': [100., 101.]}, index=pd.to_datetime(['2026-11-30', '2026-12-01']))
    original = baseline.copy()
    incoming = pd.DataFrame({'close': [102., 103.]}, index=pd.to_datetime(['2026-12-01', '2026-12-02']))
    result, revisions = extend_actual_history(baseline, incoming, session='2026-12-02', fields=('close',))
    assert revisions == ['2026-12-01']
    assert result.close.tolist() == [100., 102., 103.]
    pd.testing.assert_frame_equal(baseline, original)
    recovered, revisions = extend_actual_history(result, incoming, session='2026-12-02', fields=('close',))
    pd.testing.assert_frame_equal(result, recovered)
    assert revisions == []


def test_actual_snapshot_publication_recovers_without_acquisition(tmp_path, monkeypatch):
    from factorlab.experiments import maintenance_signal_data as data
    from factorlab.strategies.v179_v182_native import TICKERS

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 1, 22, tzinfo=timezone.utc)

    monkeypatch.setattr(data, 'datetime', Clock)
    history = tmp_path / 'history'
    history.mkdir()
    snapshots = tmp_path / 'snapshots'
    directory = tmp_path / 'work'
    directory.mkdir()
    frames = {}
    for symbol in [*TICKERS, '^SP500TR']:
        frame = pd.DataFrame(dict(close=[100., 101.]), index=pd.to_datetime(['2026-11-30', '2026-12-01']))
        if symbol != '^SP500TR':
            for field, value in dict(open=100., volume=1000., raw_close=100., raw_open=100.,
                                     raw_volume=1000., adjust_ratio=1.).items():
                frame[field] = value
            for field in ('raw_received_at', 'adjusted_received_at'):
                frame[field] = '2026-12-01T21:01:00Z'
        name = 'benchmark' if symbol == '^SP500TR' else symbol
        frame.iloc[:1].to_parquet(history / (name + '.parquet'))
        frames[symbol] = frame.rename_axis('session').reset_index().assign(
            session=lambda rows: rows.session.dt.strftime('%Y-%m-%d')).to_dict('records')
    calls = []

    def transport(configuration, **kwargs):
        calls.append(kwargs)
        return dict(frames=frames, acquired_at='2026-12-01T21:01:00Z')

    handler = data.ActualSnapshotHandler(transport)
    context = dict(configuration=dict(actual_history_root=str(history), snapshot_root=str(snapshots),
                   actual_source_identity='alpaca-iex', actual_source_transport={}), period='2026-12',
                   session='2026-12-01', now='2026-12-01T22:00:00Z', due_at='2026-12-01T21:00:00Z',
                   deadline='2026-12-07T14:30:00Z')
    work = handler.prepare(context)
    receipt = handler.execute(work, directory, 'acquire')
    assert handler.recover(work, directory, 'acquire') == receipt
    assert handler.execute(work, directory, 'acquire') == receipt
    assert len(calls) == 1
    snapshot = json.loads((snapshots / '2026-12' / 'snapshot.json').read_text())
    assert snapshot['source_identity'] == 'alpaca-iex'
    assert not any(snapshot['revisions'].values())
    context.update(period='2027-01', session='2027-01-04')
    advanced = handler.prepare(context)
    assert advanced.payload['history_root'] == str(snapshots / '2026-12')
    assert advanced.inputs != work.inputs


def test_actual_transport_waits_for_unavailable_monthly_bars(monkeypatch):
    from factorlab.experiments import maintenance_owner
    from factorlab.experiments.maintenance_signal_data import acquire_actual_source

    class Owner:
        options = []
        host = 'test-owner'

        def _run(self, arguments, *, input):
            return json.dumps({'raw': [], 'all': []})

    monkeypatch.setattr(maintenance_owner, 'SSHOwner', lambda configuration: Owner())
    with pytest.raises(NotReady, match='monthly bars are not available'):
        acquire_actual_source(dict(owner={'python': 'python'}, credential_file='test-config'),
                              start=pd.Timestamp('2026-11-01'), overlap=pd.Timestamp('2026-11-25'),
                              session='2026-12-01')


def test_actual_history_rejects_source_identity_change(tmp_path):
    from factorlab.experiments.maintenance_signal_data import ActualSnapshotHandler
    prior = tmp_path / '2026-11'
    prior.mkdir()
    (prior / 'snapshot.json').write_text(json.dumps({'source_identity': 'other-source'}))
    context = dict(configuration=dict(actual_history_root=str(tmp_path), snapshot_root=str(tmp_path),
                                     actual_source_identity='alpaca-iex'),
                   period='2026-12', now='2026-12-01T22:00:00Z', due_at='2026-12-01T21:00:00Z')
    with pytest.raises(ValueError, match='across source identities'):
        ActualSnapshotHandler().prepare(context)


def test_contract_separate_consumer_packages():
    consumers = [dict(strategy=strategy, instance_id=strategy, account_id=strategy+'-account',
                      capital=str(capital), baselines={'2027-01': dict(expected_active=strategy+'-active', artifact_path='baseline.json')})
                 for strategy, capital in [('v179', 50000), ('v182', 75000)]]
    contract = build_contract(dict(id='ridge', start='2027-01-01T00:00:00Z', consumers=consumers))
    assert [node['id'] for node in contract['nodes']] == [
        'freeze', 'train', 'v179_package', 'v179_deploy', 'v182_package', 'v182_deploy']
    assert contract['nodes'][2]['parameters']['capital'] == '50000'
    assert contract['nodes'][4]['parameters']['capital'] == '75000'


def test_package_preserves_instance_configuration(tmp_path, monkeypatch):
    from factorlab.experiments.maintenance_ridge import PackageHandler
    from factorlab.strategies import v179_v182_runtime as runtime
    artifact = tmp_path / 'artifact.json'
    artifact.write_text(json.dumps(dict(omit_sndk=False, covered_end='2027-01-04', models={})))
    receipt = dict(path=str(artifact), sha256=sha256(artifact.read_bytes()).hexdigest())
    calls = []

    def builder(**kwargs):
        calls.append(kwargs)
        kwargs['destination'].write_bytes(b'package')
        return dict(package_id='package-id')

    monkeypatch.setattr(runtime, 'build_v179_package', builder)
    monkeypatch.setattr(runtime, 'build_v182_package', builder)
    from factorlab.strategies import package, qlib_blend_ridge
    monkeypatch.setattr(package, 'install_package', lambda archive, releases: (releases / 'package-id', {'package_id': 'package-id'}))
    monkeypatch.setattr(qlib_blend_ridge, 'verify_ridge_artifact_compatibility', lambda old, new: None)
    handler = PackageHandler()
    for strategy, capital in [('v179', '50000'), ('v182', '75000')]:
        context = dict(period='2027-01', node=dict(parameters=dict(strategy=strategy, account_id=strategy, capital=capital)),
                       configuration=dict(commit='a' * 40, baseline_artifact_path=str(artifact), releases=str(tmp_path / 'releases')),
                       dependencies=dict(train=dict(artifacts={'train/ridge_artifact.json': receipt})))
        work = handler.prepare(context)
        directory = tmp_path / strategy
        directory.mkdir()
        result = handler.execute(work, directory, strategy)
        assert handler.recover(work, directory, strategy) == result
    assert [call['capital'] for call in calls] == ['50000', '75000']
    assert [call['account_id'] for call in calls] == ['v179', 'v182']
    assert all(call['omit_sndk'] is False and call['code_commit'] == 'a' * 40 for call in calls)


def _write_actual_frames(root, sessions, *, close_values, raw_close_values=None):
    from factorlab.strategies.v179_v182_native import TICKERS
    raw_close_values = raw_close_values or close_values
    frames = {}
    index = pd.to_datetime(sessions)
    for symbol in [*TICKERS, '^SP500TR']:
        if symbol == '^SP500TR':
            frame = pd.DataFrame({'close': list(close_values)}, index=index)
        else:
            ratio = [c / r for c, r in zip(close_values, raw_close_values)]
            frame = pd.DataFrame(dict(
                close=list(close_values),
                open=list(close_values),
                volume=[1000.0] * len(sessions),
                raw_close=list(raw_close_values),
                raw_open=list(raw_close_values),
                raw_volume=[1000.0] * len(sessions),
                adjust_ratio=ratio,
                raw_received_at=['2026-12-01T21:01:00Z'] * len(sessions),
                adjusted_received_at=['2026-12-01T21:01:00Z'] * len(sessions),
            ), index=index)
        if root is not None:
            name = 'benchmark.parquet' if symbol == '^SP500TR' else symbol + '.parquet'
            frame.to_parquet(root / name)
        frames[symbol] = frame.rename_axis('session').reset_index().assign(
            session=lambda rows: rows.session.dt.strftime('%Y-%m-%d')).to_dict('records')
    return frames


def _build_minimal_signal_release(releases, *, artifact, commit, version='1.0', declare_fitted_months=False):
    from factorlab.strategies.package import install_package
    from factorlab.strategies.qlib_blend_ridge import dump_artifact_python_module
    from factorlab.strategies.signal_package import build_signal_package
    source = releases.parent / f'src-{version}'
    source.mkdir(parents=True, exist_ok=True)
    (source / 'signal_entry.py').write_text('def calculate_signal(*args, **kwargs): return {}\n', encoding='utf-8')
    (source / 'model_artifact.py').write_text(dump_artifact_python_module(artifact), encoding='utf-8')
    archive = releases.parent / f'base-{version}.zip'
    metadata = dict(
        file='private_signal/model_artifact.py',
        kind=artifact['kind'],
        schema_version=artifact['schema_version'],
        artifact_sha256=artifact['artifact_sha256'],
        covered_start=artifact['covered_start'],
        covered_end=artifact['covered_end'],
        omit_sndk=artifact['omit_sndk'],
    )
    if declare_fitted_months:
        metadata['fitted_months'] = len(artifact['models'])
    build_signal_package(
        private_source=source,
        source_files=['signal_entry.py', 'model_artifact.py'],
        signal_module='signal_entry',
        account_id='offline-validation',
        capital='20000',
        configuration=dict(
            strategy_id='P17_DYNAMIC_TEST',
            version=version,
            state_version='1',
            signal_interface='sleeve_signal',
            signal_parameters={},
            order_conversion=dict(factory_version=208),
            input_columns=['AAPL', 'BA'],
            trade_symbols=['AAPL'],
            symbol_mapping={'AAPL': 'AAPL', 'BA': 'BA'},
            reference_source='ALPACA:iex',
            benchmark_series='^SP500TR',
            history_limit=2,
            execution=dict(order_types=['LIMIT'], time_in_force=['DAY'],
                           fractional_quantities=True, shorting=True, reduce_only=False),
            portfolio=dict(variant='expanded_dynamic', method='dynamic', symbols=['AAPL'],
                           sleeves=[]),
        ),
        code_commit=commit,
        destination=archive,
        evidence=dict(offline_training=True, model_artifact_sha256=artifact['artifact_sha256']),
        model_artifact=metadata,
    )
    installed, manifest = install_package(archive, releases)
    return installed, manifest


def _fake_ridge_artifact(month, *, slope, commit, provenance=None):
    from factorlab.strategies.qlib_blend_ridge import (
        ARTIFACT_KIND, FEATURE_NAMES, LABEL_MATURITY_SESSIONS, MIN_TRAIN_DAYS,
        RIDGE_ALPHA, SCHEMA_VERSION, TRAIN_LOOKBACK_SESSIONS,
        canonical_artifact_digest, validate_ridge_artifact,
    )
    from factorlab.strategies.v179_v182_native import TICKERS
    eff = pd.Timestamp(month + '-01')
    cutoff = eff - pd.Timedelta(days=7)
    start = eff - pd.Timedelta(days=760)
    artifact = dict(
        schema_version=SCHEMA_VERSION,
        kind=ARTIFACT_KIND,
        alpha=RIDGE_ALPHA,
        min_train_days=MIN_TRAIN_DAYS,
        train_lookback_sessions=TRAIN_LOOKBACK_SESSIONS,
        label_maturity_sessions=LABEL_MATURITY_SESSIONS,
        feature_names=list(FEATURE_NAMES),
        eligible_symbols=list(TICKERS),
        omit_sndk=False,
        covered_start=str(start.date()),
        covered_end=month + '-04',
        covered_months=[month],
        insufficient_months=[],
        models={month: dict(
            month=month,
            effective_from_signal_date=str(eff.date()),
            label_maturity_date=str(eff.date()),
            train_start=str(start.date()),
            train_cutoff=str(cutoff.date()),
            train_days=504,
            train_rows=4000,
            scaler_mean=[0.0] * len(FEATURE_NAMES),
            scaler_scale=[1.0] * len(FEATURE_NAMES),
            ridge_coef=[float(slope)] + [0.0] * (len(FEATURE_NAMES) - 1),
            ridge_intercept=0.1,
        )},
        provenance=dict(provenance or dict(source_identity='alpaca-iex', target_month=month, code_commit=commit)),
    )
    artifact['artifact_sha256'] = canonical_artifact_digest(artifact)
    return validate_ridge_artifact(artifact)


def test_signal_coordinator_full_dag_and_interruption_recovery(tmp_path, monkeypatch, research_task_receipts):
    from factorlab.experiments import maintenance_signal_data as data
    from factorlab.experiments.maintenance import Coordinator, MaintenanceStore, Registry
    from factorlab.experiments.maintenance_ridge import register
    from factorlab.strategies.package import load_package_sources, verify_packaged_model_artifact

    commit = 'a' * 40
    record_receipts = research_task_receipts(commit)
    now_clock = [datetime(2026, 12, 1, 22, 0, tzinfo=timezone.utc)]

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now_clock[0]

    monkeypatch.setattr(data, 'datetime', Clock)

    history = tmp_path / 'history'
    history.mkdir()
    snapshots = tmp_path / 'snapshots'
    releases = tmp_path / 'releases'
    releases.mkdir()
    _write_actual_frames(history, ['2026-11-30'], close_values=[100.0])
    dec_frames = _write_actual_frames(None, ['2026-11-30', '2026-12-01'], close_values=[100.0, 101.0])

    base_artifact = _fake_ridge_artifact('2026-11', slope=1.5, commit=commit)
    base_dir, base_manifest = _build_minimal_signal_release(releases, artifact=base_artifact, commit=commit)

    counters = dict(acquire=0, train=0, deploy=0)
    interrupt_stage = {'acquire': True, 'train': True, 'deploy': True}
    deployed = {'active': base_manifest['package_id'], 'switches': {}}

    def transport(configuration, **kwargs):
        counters['acquire'] += 1
        return dict(frames=dec_frames, acquired_at='2026-12-01T21:05:00Z')

    def dispatch(manifest_path, output):
        counters['train'] += 1
        manifest = json.loads(Path(manifest_path).read_text(encoding='utf-8'))
        params = manifest['tasks'][0]['parameters']
        assert params['target_month'] == '2026-12'
        assert params['target_month_only'] is True
        assert params['source_identity'] == 'alpaca-iex'
        task_dir = Path(output) / 'train'
        task_dir.mkdir(parents=True, exist_ok=True)
        monthly = _fake_ridge_artifact('2026-12', slope=2.5, commit=commit,
                                       provenance={k: params[k] for k in ('source_identity', 'input_identity', 'data_revisions')})
        (task_dir / 'ridge_artifact.json').write_text(json.dumps(monthly), encoding='utf-8')
        (task_dir / 'report.json').write_text(json.dumps({'ok': True}), encoding='utf-8')
        record_receipts(manifest_path, output)
        (Path(output) / 'state.json').write_text(json.dumps({'state': 'SUCCEEDED', 'commit': commit}), encoding='utf-8')
        if interrupt_stage['train']:
            interrupt_stage['train'] = False
            raise KeyboardInterrupt('crash after train output')
        return {'state': 'SUCCEEDED'}

    class FakeDeployDelegate:
        def prepare(self, context):
            from factorlab.experiments.maintenance import Work
            params = context['node']['parameters']
            pkg = context['dependencies'][params['dependency']]
            return Work(inputs=dict(package_id=pkg['package_id'], expected_active=params['expected_active']),
                        parameters=dict(instance_id=params['instance_id']),
                        payload=dict(package_id=pkg['package_id']))

        def recover(self, work, directory, operation):
            return deployed['switches'].get(operation)

        def execute(self, work, directory, operation):
            counters['deploy'] += 1
            assert deployed['active'] == work.inputs['expected_active']
            deployed['active'] = work.inputs['package_id']
            receipt = dict(status='ACTIVATED', active=deployed['active'],
                           package_id=work.inputs['package_id'], selection_id=operation)
            deployed['switches'][operation] = receipt
            if interrupt_stage['deploy']:
                interrupt_stage['deploy'] = False
                raise KeyboardInterrupt('crash after remote activation')
            return receipt

    def make_coordinator():
        registry = Registry()
        register(registry, dispatch=dispatch, deployment=FakeDeployDelegate())
        orig_acquire = data.ActualSnapshotHandler(transport)

        class InterruptingAcquire(data.ActualSnapshotHandler):
            def __init__(self):
                super().__init__(transport)

            def execute(self, work, directory, operation):
                receipt = super().execute(work, directory, operation)
                if interrupt_stage['acquire']:
                    interrupt_stage['acquire'] = False
                    raise KeyboardInterrupt('crash after atomic snapshot publish')
                return receipt

        registry.handlers[('ridge_actual_snapshot', '1')] = InterruptingAcquire()
        store = MaintenanceStore(tmp_path / 'maintenance.sqlite')
        return Coordinator(store, registry, tmp_path / 'jobs', cpu=2, memory_mb=8192, workers=1)

    contract = build_contract(dict(
        id='p17-signal-monthly',
        start='2026-12-01T00:00:00Z',
        commit=commit,
        consumer_kind='signal',
        actual_history_root=str(history),
        snapshot_root=str(snapshots),
        actual_source_identity='alpaca-iex',
        actual_source_transport={},
        releases=str(releases),
        consumers=[dict(
            strategy='expanded_dynamic',
            instance_id='P17_DYNAMIC',
            baseline_release=str(base_dir),
        )],
    ))

    # Three crashes (after acquire, after train, after deploy) + final recovery tick
    for _ in range(3):
        with pytest.raises(KeyboardInterrupt):
            make_coordinator().tick(contract, now='2026-12-01T22:00:00Z')
    final_state = make_coordinator().tick(contract, now='2026-12-01T22:05:00Z')

    assert {n['state'] for n in final_state['nodes']} == {'SUCCEEDED'}
    assert counters == dict(acquire=1, train=1, deploy=1)

    # Extra idempotent tick does not rerun any stage
    make_coordinator().tick(contract, now='2026-12-01T22:10:00Z')
    assert counters == dict(acquire=1, train=1, deploy=1)

    # Verify newly activated release keeps 2026-11 intact and appends 2026-12
    new_release = releases / deployed['active']
    manifest, sources = load_package_sources(new_release)
    merged_artifact = verify_packaged_model_artifact(manifest, sources)
    assert sorted(merged_artifact['models']) == ['2026-11', '2026-12']
    assert merged_artifact['models']['2026-11']['ridge_coef'][0] == 1.5
    assert merged_artifact['models']['2026-12']['ridge_coef'][0] == 2.5


def test_signal_coordinator_revision_and_multimonth_advancement(tmp_path, monkeypatch, research_task_receipts):
    from factorlab.experiments import maintenance_owner, maintenance_signal_data as data
    from factorlab.experiments.maintenance import Coordinator, MaintenanceStore, Registry
    from factorlab.experiments.maintenance_ridge import register
    from factorlab.strategies.package import load_package_sources, verify_packaged_model_artifact

    commit = 'b' * 40
    record_receipts = research_task_receipts(commit)
    now_clock = [datetime(2026, 12, 1, 22, 0, tzinfo=timezone.utc)]

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now_clock[0]

    monkeypatch.setattr(data, 'datetime', Clock)

    history = tmp_path / 'history'
    history.mkdir()
    snapshots = tmp_path / 'snapshots'
    releases = tmp_path / 'releases'
    releases.mkdir()
    _write_actual_frames(history, ['2026-11-30'], close_values=[100.0])

    base_artifact = _fake_ridge_artifact('2026-11', slope=1.0, commit=commit)
    _, base_manifest = _build_minimal_signal_release(
        releases, artifact=base_artifact, commit=commit, declare_fitted_months=True,
    )
    active_state = {'active': base_manifest['package_id']}
    monkeypatch.setattr(maintenance_owner, 'SSHOwner', lambda configuration:
                        lambda action, message: {'active': active_state['active']})

    # December has a historical close revision on 2026-11-30 (100.0 -> 99.5), January advances from December snapshot
    dec_sessions = ['2026-11-30', '2026-12-01']
    jan_sessions = [str(d.date()) for d in pd.bdate_range('2026-12-01', '2027-01-04') if str(d.date()) not in ('2026-12-25', '2027-01-01')]
    jan_sessions = ['2026-11-30'] + jan_sessions
    dec_frames = _write_actual_frames(None, dec_sessions, close_values=[99.5, 101.0], raw_close_values=[100.0, 101.0])
    jan_frames = _write_actual_frames(None, jan_sessions, close_values=[99.5] + [101.0 + i * 0.1 for i in range(len(jan_sessions) - 1)],
                                      raw_close_values=[100.0] + [101.0 + i * 0.1 for i in range(len(jan_sessions) - 1)])

    seen_trains = []
    seen_deploys = []

    def transport(configuration, *, session, **kwargs):
        if session == '2026-12-01':
            return dict(frames=dec_frames, acquired_at='2026-12-01T21:05:00Z')
        return dict(frames=jan_frames, acquired_at='2027-01-04T21:05:00Z')

    def dispatch(manifest_path, output):
        manifest = json.loads(Path(manifest_path).read_text(encoding='utf-8'))
        params = manifest['tasks'][0]['parameters']
        seen_trains.append(params)
        month = params['target_month']
        slope = 2.0 if month == '2026-12' else 3.0
        task_dir = Path(output) / 'train'
        task_dir.mkdir(parents=True, exist_ok=True)
        monthly = _fake_ridge_artifact(month, slope=slope, commit=commit,
                                       provenance={k: params[k] for k in ('source_identity', 'input_identity', 'data_revisions')})
        (task_dir / 'ridge_artifact.json').write_text(json.dumps(monthly), encoding='utf-8')
        (task_dir / 'report.json').write_text(json.dumps({'ok': True}), encoding='utf-8')
        record_receipts(manifest_path, output)
        (Path(output) / 'state.json').write_text(json.dumps({'state': 'SUCCEEDED', 'commit': commit}), encoding='utf-8')
        return {'state': 'SUCCEEDED'}

    class TrackingDeploy:
        def prepare(self, context):
            from factorlab.experiments.maintenance import Work
            params = context['node']['parameters']
            pkg = context['dependencies'][params['dependency']]
            return Work(inputs=dict(package_id=pkg['package_id'], expected_active=params['expected_active']),
                        parameters=dict(instance_id=params['instance_id']),
                        payload=dict(package_id=pkg['package_id']))

        def recover(self, work, directory, operation):
            return None

        def execute(self, work, directory, operation):
            assert active_state['active'] == work.inputs['expected_active']
            seen_deploys.append((work.inputs['expected_active'], work.inputs['package_id']))
            active_state['active'] = work.inputs['package_id']
            return dict(status='ACTIVATED', active=active_state['active'],
                        package_id=work.inputs['package_id'], selection_id=operation)

    registry = Registry()
    register(registry, dispatch=dispatch, deployment=TrackingDeploy())
    registry.handlers[('ridge_actual_snapshot', '1')] = data.ActualSnapshotHandler(transport)
    coordinator = Coordinator(MaintenanceStore(tmp_path / 'maintenance.sqlite'), registry,
                              tmp_path / 'jobs', cpu=2, memory_mb=8192, workers=1)

    contract = build_contract(dict(
        id='p17-signal-monthly',
        start='2026-12-01T00:00:00Z',
        commit=commit,
        consumer_kind='signal',
        actual_history_root=str(history),
        snapshot_root=str(snapshots),
        actual_source_identity='alpaca-iex',
        actual_source_transport={},
        owner=dict(database='owner-db'),
        releases=str(releases),
        consumers=[dict(
            strategy='expanded_dynamic',
            instance_id='P17_DYNAMIC',
            follow_active=True,
        )],
    ))

    # Month 1: 2026-12 (captures revision on 2026-11-30 and leaves original baseline untouched)
    state_dec = coordinator.tick(contract, now='2026-12-01T22:00:00Z')
    assert {n['state'] for n in state_dec['nodes']} == {'SUCCEEDED'}
    dec_pkg = active_state['active']
    assert dec_pkg != base_manifest['package_id']
    assert seen_trains[0]['data_revisions']['AAPL'] == ['2026-11-30']
    assert pd.read_parquet(history / 'AAPL.parquet').loc[pd.Timestamp('2026-11-30'), 'close'] == 100.0
    assert pd.read_parquet(snapshots / '2026-12' / 'AAPL.parquet').loc[pd.Timestamp('2026-11-30'), 'close'] == 99.5

    # Month 2: 2027-01 (advances from immutable 2026-12 snapshot & active December release)
    now_clock[0] = datetime(2027, 1, 4, 22, 0, tzinfo=timezone.utc)
    state_jan = coordinator.tick(contract, now='2027-01-04T22:00:00Z')
    assert {n['state'] for n in state_jan['nodes']} == {'SUCCEEDED'}
    jan_pkg = active_state['active']
    assert seen_deploys == [(base_manifest['package_id'], dec_pkg), (dec_pkg, jan_pkg)]
    assert seen_trains[1]['input_identity'] != seen_trains[0]['input_identity']
    assert seen_trains[1]['data_revisions']['AAPL'] == []

    manifest, sources = load_package_sources(releases / jan_pkg)
    merged = verify_packaged_model_artifact(manifest, sources)
    assert manifest['model_artifact']['fitted_months'] == 3
    assert sorted(merged['models']) == ['2026-11', '2026-12', '2027-01']
    assert [merged['models'][m]['ridge_coef'][0] for m in ('2026-11', '2026-12', '2027-01')] == [1.0, 2.0, 3.0]
