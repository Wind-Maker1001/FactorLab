import json
from datetime import datetime, timezone
from hashlib import sha256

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
