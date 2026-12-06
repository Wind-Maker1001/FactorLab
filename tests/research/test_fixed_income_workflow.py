import json
from pathlib import Path
import runpy

import pytest

from factorlab.experiments.fixed_income import admission_bytes, run_fixed_income, validate_inputs
from factorlab.experiments.research_tasks import load_manifest
from factorlab.experiments.research_workloads import admission_task


@pytest.fixture
def prepared(tmp_path):
    prepare=runpy.run_path(str(Path(__file__).resolve().parents[2]/'tools/research/prepare_fixed_income.py'))['prepare']
    root=tmp_path/'input'
    prepare(root,'a'*40)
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
    data['calendar']['end']='2025-01-01'
    paths['data'].write_text(json.dumps(data))
    with pytest.raises(ValueError,match='coverage'):
        validate_inputs(paths)
