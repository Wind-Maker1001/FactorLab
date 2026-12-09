"""Registered consumer contracts; installed-worker lifecycle is exercised separately."""
from dataclasses import asdict
import json
import numpy as np
import pandas as pd
import pytest
from factorlab.experiments.financial_econometrics import validate_inputs, run_financial_econometrics
from factorlab.research.financial_econometrics import EconometricDesign


def test_consumer_retains_failed_model_and_fixed_family(tmp_path):
    times = pd.date_range('2020-01-01', periods=20, tz='UTC')
    pd.DataFrame({'time':times,'x':np.ones(20),'y':np.arange(20)}).to_parquet(tmp_path/'data.parquet')
    design=EconometricDesign(y='y',x=('x',),calendar=tuple(t.isoformat() for t in times),
        identity={'source':'controlled'},units={'y':'fraction','x':'unit'},currency='USD')
    definition=dict(schema_version=1,method='ols',qualification='CONTROLLED',hypotheses=['x'],family=['x','missing'],
        options={},design=asdict(design))
    (tmp_path/'definition.json').write_text(json.dumps(definition),encoding='utf-8')
    inputs={'definition':tmp_path/'definition.json','data':tmp_path/'data.parquet'}
    report=run_financial_econometrics(inputs,tmp_path)
    result=json.loads((tmp_path/'study.json').read_text())
    assert result['result']['status']=='FAILED'
    assert result['result']['failures']==['RANK_DEFICIENT']
    assert result['family']==['x','missing']
    assert report['qualification']=='CONTROLLED'
    from factorlab.experiments.research_records import start_task
    from factorlab.experiments.tracker import ExperimentTracker
    definition['qualification']='HISTORICAL_ASSOCIATION_DATA_LIMITED'
    (tmp_path/'definition.json').write_text(json.dumps(definition),encoding='utf-8')
    task=dict(id='bounded-study',entry='financial_econometrics',parameters={},
        inputs={'definition':'definition.json','data':'data.parquet'},device='cpu',
        memory_budget_mb=1024,gpu_memory_limit_mb=None,timeout_seconds=30,
        outputs=['definition.json','study.json'])
    start_task(task,{'commit':'a'*40},tmp_path/'manifest.json',tmp_path/'batch',{})
    record=ExperimentTracker(tmp_path/'batch'/'tracker').get_run('bounded-study-start')
    assert record['payload']['run']['qualification']=='REAL_CANDIDATE'


def test_consumer_rejects_undeclared_family_and_unused_input(tmp_path):
    definition=dict(schema_version=1,method='ols',qualification='CONTROLLED',hypotheses=['not-in-family'],
        family=['x'],options={})
    path=tmp_path/'definition.json'
    path.write_text(json.dumps(definition))
    with pytest.raises(ValueError,match='frozen family'):
        validate_inputs({'definition':path,'data':tmp_path/'data.parquet'})
