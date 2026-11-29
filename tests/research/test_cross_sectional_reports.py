"""Research reports must preserve legitimate no-candidate outcomes."""
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace


def test_neighborhood_report_accepts_no_surviving_candidates(tmp_path):
    path = Path(__file__).resolve().parents[2]/'tools/research/analyze_cross_sectional_neighborhoods.py'
    spec = importlib.util.spec_from_file_location('cross_sectional_neighborhood_report', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    config = tmp_path/'config.json'
    config.write_text(json.dumps(dict(candidates=[])))
    results = tmp_path/'results'
    fold = results/'fold-01'
    fold.mkdir(parents=True)
    (fold/'economic-validation-lock.json').write_text(json.dumps(dict(fold=dict(id='fold-01'), selected=[])))
    output = tmp_path/'report'
    module.run(SimpleNamespace(config=config, results=results, output=output))
    report = json.loads((output/'summary.json').read_text())
    assert report['neighborhoods'] == []
    assert (output/'validation-neighbors.csv').read_text().startswith('fold,rank,')
