"""Fixed-family result collection retains unavailable declared hypotheses."""
import importlib.util
import json
from pathlib import Path
import pytest


def test_collection_does_not_shrink_family_when_results_are_missing(tmp_path):
    script=Path(__file__).resolve().parents[2]/'tools/research/p22_03_results.py'
    spec=importlib.util.spec_from_file_location('p22_03_results',script)
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    inputs=tmp_path/'inputs'
    batch=tmp_path/'batch'
    inputs.mkdir()
    batch.mkdir()
    tasks=[]
    for name in ('a','b'):
        definition=dict(method='ols',qualification='CONTROLLED',hypotheses=[name],family=['a','b','c'],
            primary_coefficient='x',inference='frozen_family_test')
        (inputs/(name+'.json')).write_text(json.dumps(definition))
        tasks.append(dict(id=name,inputs={'definition':name+'.json'}))
    (batch/'a').mkdir()
    (batch/'a'/'study.json').write_text(json.dumps(dict(result=dict(status='OK',coefficients={
        'x':dict(estimate=2.,p_value=.01)}),performance={})))
    manifest=inputs/'manifest.json'
    manifest.write_text(json.dumps(dict(commit='a'*40,tasks=tasks)))
    module.collect(manifest,batch,tmp_path/'results')
    denominator=json.loads((tmp_path/'results'/'test-denominator.json').read_text())
    assert len(denominator)==3
    assert denominator[0]['holm_p_value']==pytest.approx(.03)
    assert denominator[1]['holm_p_value'] is None
    assert denominator[2]['raw_p_value'] is None
