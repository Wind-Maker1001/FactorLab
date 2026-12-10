import json
from pathlib import Path
from datetime import date, timedelta
from math import exp

import pytest

from factorlab.experiments.fixed_income import admission_bytes, run_fixed_income, validate_inputs
from factorlab.experiments.research_tasks import load_manifest
from factorlab.experiments.research_workloads import admission_task


@pytest.fixture
def prepared(tmp_path):
    root = tmp_path / 'input'
    root.mkdir()
    def save(name, value):
        (root / name).write_text(json.dumps(value), encoding='utf-8')
    start, end = date(2052, 1, 1), date(2063, 1, 1)
    calendar = dict(identity='SYNTHETIC_ALL_DATES', start=start.isoformat(), end=end.isoformat(),
        business_dates=[(start + timedelta(days=i)).isoformat() for i in range((end-start).days+1)])
    curve = dict(identity='SYNTHETIC_FLAT_CURVE', as_of='2052-01-01T00:00:00+00:00',
        built_at='2052-01-01T00:00:00+00:00', source='SYNTHETIC_QUOTES', currency='USD',
        instruments=['SYNTHETIC_1Y','SYNTHETIC_3Y','SYNTHETIC_10Y'],
        quote_convention='continuous_zero_decimal_ACT365F', times=[0,1,3,10],
        discounts=[1,exp(-.035),exp(-.105),exp(-.35)], qualification='CONTROLLED')
    positions = [dict(bond=dict(identity=identity,currency='USD',face=100,coupon=coupon,
        frequency=frequency,issue='2052-01-01',maturity=f'{year}-01-01',
        day_count='ACT/365F' if kind=='zero' else 'ACT/ACT ICMA',kind=kind),quantity=quantity)
        for identity,year,coupon,frequency,kind,quantity in [
            ('SYNTHETIC_SHORT',2054,.025,2,'fixed',12),
            ('SYNTHETIC_MEDIUM',2057,.055,2,'fixed',18),
            ('SYNTHETIC_ZERO',2060,0,0,'zero',7)]]
    save('controlled-data.json', dict(calendar=calendar, curve=curve, positions=positions))
    save('controlled-definition.json', dict(schema_version=1,qualification='CONTROLLED',
        settlement='2052-03-17', data_identity='SYNTHETIC_FIXED_INCOME',
        limitations=['Invented inputs, not empirical evidence'], scenarios=[
            dict(id='parallel-up-100bp',node_shifts=[.01,.01,.01]),
            dict(id='parallel-down-100bp',node_shifts=[-.01,-.01,-.01]),
            dict(id='middle-node-up',node_shifts=[0,.0025,0])]))
    save('qualification-definition.json', dict(schema_version=1,qualification='DATA_LIMITED',
        settlement=None,scenarios=[],data_identity='SYNTHETIC_UNQUALIFIED',
        limitations=['Synthetic candidate has no curve or cashflow binding']))
    save('qualification-data.json', dict(candidates=[dict(source='SYNTHETIC_SOURCE',
        evidence='synthetic-inventory',status='DATA_LIMITED',detail='No bound curve observations')],
        missing_requirements=['immutable source/version identity','bond cashflow and curve binding']))
    tasks = [dict(id=name,entry='fixed_income',parameters={},
        inputs=dict(definition=name+'-definition.json',data=name+'-data.json'),device='cpu',
        memory_budget_mb=1024,gpu_memory_limit_mb=None,timeout_seconds=300,
        outputs=['definition.json','study.json']) for name in ('controlled','qualification')]
    save('manifest.json',dict(schema_version=1,commit='a'*40,timeout_seconds=900,budget_cu=0,tasks=tasks))
    return root


def inputs(root,name):
    return dict(definition=root/(name+'-definition.json'),data=root/(name+'-data.json'))


def test_admission_does_not_value(prepared,monkeypatch):
    def unexpected(*args,**kwargs):
        raise AssertionError('admission must not value portfolio')
    monkeypatch.setattr('factorlab.experiments.fixed_income.portfolio_risk',unexpected)
    assert admission_bytes(inputs(prepared,'controlled'))>256*1024**2


def test_manifest_and_study(prepared,tmp_path):
    manifest=load_manifest(prepared/'manifest.json')
    for task in manifest['tasks']:
        admission_task(task,prepared)
    output=tmp_path/'output'
    output.mkdir()
    result=run_fixed_income(inputs(prepared,'controlled'),output)
    study=json.loads((output/'study.json').read_text())
    assert result['qualification']=='CONTROLLED'
    assert study['evaluation']['kind']=='fixed_income_scenario'
    assert study['evaluation']['financial_evidence'] is False
    assert study['scenarios'][0]['pnl']<0
    assert study['scenarios'][1]['pnl']>0
    assert len(study['metrics']['key_rate_dv01'])==3
    assert study['historical_return_evidence'] is False


def test_data_limited_never_invents_risk(prepared,tmp_path):
    output=tmp_path/'limited'
    output.mkdir()
    result=run_fixed_income(inputs(prepared,'qualification'),output)
    study=json.loads((output/'study.json').read_text())
    assert result['qualification']=='DATA_LIMITED'
    assert study['metrics'] is None
    assert study['scenarios']==[]
    assert study['candidate_audit']['missing_requirements']


def test_tracker_preserves_scenario_metrics_and_qualification(prepared,tmp_path):
    from factorlab.experiments.research_records import start_task, finish_task
    from factorlab.experiments.tracker import ExperimentTracker
    manifest=load_manifest(prepared/'manifest.json')
    output=tmp_path/'run'
    task=manifest['tasks'][0]
    record=start_task(task,manifest,prepared/'manifest.json',output,{})
    directory=output/task['id']
    directory.mkdir()
    run_fixed_income(inputs(prepared,'controlled'),directory)
    finish_task(record,directory,{'state':'SUCCEEDED'})
    results=ExperimentTracker(output/'tracker').query(model='fixed_income',status='SUCCEEDED')
    assert len(results)==1
    run=results[0]['payload']['run']
    assert run['validation']['financial_qualification']=='CONTROLLED'
    assert run['portfolio_metrics']['scenario/parallel-up-100bp/pnl']<0
    assert 'study.json' in run['artifacts']


def test_market_qualification_rejected(prepared):
    paths=inputs(prepared,'controlled')
    definition=json.loads(paths['definition'].read_text())
    definition['qualification']='REAL_CANDIDATE'
    paths['definition'].write_text(json.dumps(definition))
    data=json.loads(paths['data'].read_text())
    data['curve']['qualification']='QUALIFIED_MARKET'
    paths['data'].write_text(json.dumps(data))
    with pytest.raises(ValueError,match='provenance adapter'):
        validate_inputs(paths)


def test_extra_inputs_and_incomplete_calendar_rejected(prepared):
    paths=inputs(prepared,'controlled')
    with pytest.raises(ValueError,match='exactly'):
        validate_inputs(paths|{'extra':paths['data']})
    data=json.loads(paths['data'].read_text())
    data['calendar']['end']='2053-01-01'
    paths['data'].write_text(json.dumps(data))
    with pytest.raises(ValueError,match='coverage'):
        validate_inputs(paths)
