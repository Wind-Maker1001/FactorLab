"""Bounded synthetic acceptance through real Runner, Tracker and package loading."""
import json
import os
from importlib.resources import files
from pathlib import Path

import factorlab
import pytest

from factorlab.research.strategy_component_study import prepare_study, run_study
from tests.research.test_strategy_components import study_fixture


@pytest.mark.skipif(not os.environ.get('FACTORLAB_ROUND2_WHEEL_COMMIT'),
                    reason='requires a commit-pinned installed research wheel')
def test_installed_component_runner_workflow(tmp_path, monkeypatch):
    commit = os.environ['FACTORLAB_ROUND2_WHEEL_COMMIT']
    build = json.loads(files('factorlab.resources').joinpath('research-build.json').read_text())
    assert 'site-packages' in str(Path(factorlab.__file__))
    assert build['commit'] == commit
    inputs, factory, config = study_fixture(tmp_path)
    inputs['reference_observations'].write_text('{}', encoding='utf-8')
    def manifest(configuration):
        value = factory(configuration)
        value['code_commit'] = commit
        return value
    prepared = tmp_path / 'prepared'
    prepare_study(Path(__file__).resolve().parents[2] / 'examples/strategy_package_research',
        manifest, [dict(candidate_id='installed_composition', configuration=config,
                        coordinates=dict(lookback=3), selectable=True)], inputs, prepared,
        commit=commit)
    monkeypatch.setenv('FACTORLAB_RESEARCH_STRATEGY_ROOT', str(prepared / 'releases'))
    report = run_study(prepared / 'study-plan.json', tmp_path / 'results', workers=1)
    assert report['candidates'][0]['status'] == 'COMPLETED', report['candidates'][0]
    checkpoints = list((tmp_path / 'results').glob('**/checkpoint.json'))
    assert len(checkpoints) == 1
    assert json.loads(checkpoints[0].read_text())['committed_count'] > 0
