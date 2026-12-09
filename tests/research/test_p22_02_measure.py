"""Exercise the RSS launcher against a real installed study subprocess."""
import importlib.util
from importlib.resources import files
import json
from pathlib import Path
import pytest

from factorlab.research.strategy_component_study import prepare_study
from tests.research.test_strategy_components import study_fixture


@pytest.mark.skipif(not files('factorlab.resources').joinpath('research-build.json').is_file(),
                    reason='requires a commit-pinned installed research wheel')
def test_measure_runs_sibling_study_subprocess(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location('p22_measure', root / 'tools/research/p22_02_measure.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    commit = json.loads(files('factorlab.resources').joinpath('research-build.json').read_text())['commit']
    inputs, factory, config = study_fixture(tmp_path)
    config['lookback'] = 0

    def manifest(configuration):
        value = factory(configuration)
        value['code_commit'] = commit
        return value

    prepared = tmp_path / 'prepared'
    prepare_study(root / 'examples/strategy_package_research', manifest,
                  [dict(candidate_id='synthetic', configuration=config, coordinates={}, selectable=True)],
                  inputs, prepared, commit=commit)
    monkeypatch.setenv('FACTORLAB_RESEARCH_STRATEGY_ROOT', str(prepared / 'releases'))
    output = tmp_path / 'measurement'
    module.measure(prepared / 'study-plan.json', output, 1)
    measurement = json.loads((output / 'measurement.json').read_text())
    result = json.loads((output / 'run/study-results.json').read_text())
    assert measurement['exit_code'] == 0
    assert measurement['samples'] > 0
    assert measurement['simultaneous_process_tree_peak_rss_bytes'] > 0
    assert result['candidates'][0]['status'] == 'NOT_COMPUTABLE', result
    assert result['candidates'][0]['reason'].startswith('ValueError:'), result
