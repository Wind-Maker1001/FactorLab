"""Executable task selection and optional-job publication contracts."""
import copy
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import yaml

from tools.ci.workflow_plan import build

ROOT = Path(__file__).resolve().parents[2]


def plan(files=(), affected=None, targets=(), **flags):
    return dict(schema='FACTORLAB_PR_RISK_V2', files=list(files),
                affected=list(files if affected is None else affected),
                targeted_tests=list(targets),
                **{key: flags.get(key, False) for key in ('current', 'locking', 'package', 'review')})


def test_inert_docs_skip_both_test_jobs_but_consumed_docs_do_not():
    result = build(plan(['docs/validation/example/REPORT.md']))
    assert not result['fast'] and not result['targeted']
    result = build(plan(['docs/validation/example/input.json'],
                        affected=['docs/validation/example/input.json', 'tests/test_input.py'],
                        targets=['tests/test_input.py']))
    assert result['fast'] and result['targeted']


def test_empty_targeted_does_not_start_runner_for_receipt():
    result = build(plan(['src/factorlab/forward/state.py'], current=True, locking=True))
    assert result['fast'] and result['current'] and result['locking']
    assert not result['targeted']


@pytest.mark.parametrize('path,expected', [
    ('src/factorlab/strategies/grid.py', {'cloud', 'recovery', 'grid'} - {'recovery'}),
    ('src/factorlab/integrations/alpaca/storage.py', {'cloud', 'recovery'}),
    ('tests/research/test_grid_batch_funding.py', {'grid'}),
    ('docs/user/guide.md', set()),
])
def test_legacy_specialty_trigger_coverage_preserved(path, expected):
    result = build(plan([path]))
    assert {key for key in ('cloud', 'recovery', 'grid') if result[key]} == expected


def test_precise_capabilities_replace_legacy_directory_filters():
    source = plan(['src/factorlab/strategies/example.py'], targets=['tests/test_example.py'])
    source['selection'] = dict(scope='targeted', targets=['tests/test_example.py'],
                               matrix=[dict(os='windows-latest', python='3.13')],
                               capabilities=['cloud-systemd', 'grid-economics'])
    result = build(source)
    assert result['cloud'] and result['cloud_systemd'] and result['grid']
    assert not result['cloud_software'] and not result['recovery']
    assert result['selection_source'] == 'precise'


def test_full_inventory_with_empty_targets_is_not_empty_selection():
    source = plan(['pyproject.toml'], current=True, package=True)
    source['selection'] = dict(scope='full', targets=[], matrix=[dict(targets=[])], capabilities=[])
    result = build(source)
    assert result['fast'] and result['current'] and result['package']


def test_empty_selection_cannot_hide_requirements():
    source = plan(['README.md'])
    source['selection'] = dict(scope='none', targets=[], matrix=[], capabilities=[])
    assert not build(source)['fast']
    for field, value in [('targets', ['tests/test_a.py']), ('matrix', [{}]),
                         ('capabilities', ['grid-economics'])]:
        invalid = copy.deepcopy(source)
        invalid['selection'][field] = value
        with pytest.raises(ValueError, match='empty scope'):
            build(invalid)
    source['current'] = True
    with pytest.raises(ValueError, match='contradicts'):
        build(source)


def test_unknown_capability_and_unexecuted_full_inventory_are_rejected():
    source = plan(['src/factorlab/example.py'])
    source['selection'] = dict(scope='targeted', targets=[], matrix=[], capabilities=['unknown'])
    with pytest.raises(ValueError, match='unknown execution'):
        build(source)
    source['selection'].update(scope='full', capabilities=[])
    with pytest.raises(ValueError, match='requires current'):
        build(source)


@pytest.mark.parametrize('event,measurement,publishes', [
    ('workflow_dispatch', True, False), ('workflow_dispatch', False, True),
    ('pull_request_target', False, True), ('pull_request_target', True, True),
])
def test_measurement_cannot_disable_pr_publisher(event, measurement, publishes):
    workflow = yaml.load((ROOT / '.github/workflows/factorlab-pr.yml').read_text(), Loader=yaml.BaseLoader)
    assert set(workflow['on']) == {'pull_request_target', 'workflow_dispatch'}
    assert workflow['on']['workflow_dispatch']['inputs']['measurement_only']['default'] == 'false'
    for job in ('merge-gate', 'control-review'):
        expression = workflow['jobs'][job]['if'].removeprefix('${{ ').removesuffix(' }}')
        expression = expression.replace('always()', 'True')
        expression = expression.replace('needs.risk.outputs.review', repr('true'))
        expression = expression.replace('github.event_name', repr(event))
        expression = expression.replace('inputs.measurement_only', repr(measurement))
        expression = expression.replace('&&', 'and').replace('!(', 'not (')
        assert eval(expression, {'__builtins__': {}}) is publishes
    assert not any('secrets:' in str(workflow['jobs'][name])
                   for name in ('cloud', 'recovery', 'grid'))


def test_optional_jobs_and_specialties_are_part_of_single_publisher(monkeypatch):
    workflow = yaml.load((ROOT / '.github/workflows/factorlab-pr.yml').read_text(), Loader=yaml.BaseLoader)
    jobs = workflow['jobs']
    for key in ('fast', 'targeted', 'cloud', 'recovery', 'grid'):
        assert jobs[key]['if'] == f"needs.risk.outputs.{key} == 'true'"
    assert {'cloud', 'recovery', 'grid'} <= set(jobs['merge-gate']['needs'])
    steps = jobs['risk']['steps']
    assert next(i for i, s in enumerate(steps) if s.get('id') == 'schedule') < next(
        i for i, s in enumerate(steps) if s.get('id') == 'seal')
    script = next(s['run'] for s in jobs['merge-gate']['steps'] if s.get('shell') == 'python {0}')
    response = MagicMock()
    monkeypatch.setattr('urllib.request.urlopen', response)
    for key, value in dict(GITHUB_API_URL='https://api.github.com', GITHUB_SERVER_URL='https://github.com',
                           GITHUB_REPOSITORY='owner/repo', GITHUB_RUN_ID='1', STATUS_SHA='a' * 40,
                           GH_TOKEN='test').items():
        monkeypatch.setenv(key, value)
    outputs = dict.fromkeys(('fast', 'targeted', 'cloud', 'recovery', 'grid',
                             'current', 'locking', 'package', 'review'), 'false')
    results = {name: dict(result='skipped') for name in jobs['merge-gate']['needs']}
    results['risk'] = dict(result='success', outputs=outputs)
    monkeypatch.setenv('RESULTS', json.dumps(results))
    with pytest.raises(SystemExit) as exc:
        exec(compile(script, '<gate>', 'exec'), {})
    assert not exc.value.code
    assert json.loads(response.call_args.args[0].data)['state'] == 'success'
    for flag in ('cloud', 'recovery', 'grid', 'fast', 'targeted'):
        attack = copy.deepcopy(results)
        attack['risk']['outputs'][flag] = 'true'
        monkeypatch.setenv('RESULTS', json.dumps(attack))
        with pytest.raises(SystemExit) as exc:
            exec(compile(script, '<gate>', 'exec'), {})
        assert exc.value.code
        assert json.loads(response.call_args.args[0].data)['state'] == 'failure'
