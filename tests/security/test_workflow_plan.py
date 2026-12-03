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
    scope = 'full' if flags.get('current') else 'targeted' if targets else 'none'
    matrix = [dict(python='3.13', os='windows-latest', arch='x64', scope=scope, targets=list(targets))] if scope != 'none' else []
    return dict(schema='FACTORLAB_PR_RISK_V2', files=list(files),
                affected=list(files if affected is None else affected),
                targeted_tests=list(targets),
                selection=dict(scope=scope, targets=list(targets), matrix=matrix, capabilities=[]),
                **{key: flags.get(key, False) for key in ('current', 'locking', 'package', 'review')})


def test_inert_docs_skip_both_test_jobs_but_consumed_docs_do_not():
    result = build(plan(['docs/validation/example/REPORT.md']))
    assert not result['fast'] and not result['targeted']
    result = build(plan(['docs/validation/example/input.json'],
                        affected=['docs/validation/example/input.json', 'tests/test_input.py'],
                        targets=['tests/test_input.py']))
    assert result['fast'] and result['targeted']


def test_measurement_excludes_only_control_approval():
    source = plan(['pyproject.toml'], current=True, package=True, review=True)
    ordinary = build(source)
    measurement = build(source, measurement_only=True)
    assert 'review' in ordinary['tasks']
    assert measurement['tasks'] == [task for task in ordinary['tasks'] if task != 'review']
    assert measurement['review'] and measurement['execution']
    empty = build(plan(['README.md']))
    assert empty['tasks'] == [] and not empty['execution']


def test_measurement_cli_rejects_non_dispatch_before_modifying_plan(monkeypatch, tmp_path):
    from tools.ci.workflow_plan import main
    source = tmp_path / 'risk.json'
    content = json.dumps(plan(['README.md']))
    source.write_text(content)
    output = tmp_path / 'output'
    monkeypatch.setenv('GITHUB_EVENT_NAME', 'pull_request_target')
    monkeypatch.setattr('sys.argv', ['workflow_plan', '--risk-plan', str(source),
                                   '--github-output', str(output), '--measurement-only', 'true'])
    with pytest.raises(ValueError, match='manual dispatch'):
        main()
    assert source.read_text() == content
    assert not output.exists()


def test_empty_targeted_does_not_start_runner_for_receipt():
    result = build(plan(['src/factorlab/forward/state.py'], current=True, locking=True))
    assert result['fast'] and result['current'] and result['locking']
    assert not result['targeted']


def test_missing_precise_selection_is_not_reinterpreted_by_path_filters():
    source = plan(['src/factorlab/strategies/grid.py'])
    del source['selection']
    with pytest.raises(KeyError, match='selection'):
        build(source)


def test_precise_capabilities_replace_legacy_directory_filters():
    source = plan(['src/factorlab/strategies/example.py'], targets=['tests/test_example.py'])
    source['selection'] = dict(scope='targeted', targets=['tests/test_example.py'],
                               matrix=[dict(os='windows-latest', python='3.13', arch='x64', scope='targeted',
                                            targets=['tests/test_example.py'])],
                               capabilities=['cloud-systemd', 'grid-economics'])
    result = build(source)
    assert result['cloud'] and result['cloud_systemd'] and result['grid']
    assert not result['cloud_software'] and not result['recovery']
    assert result['selection_source'] == 'precise'


def test_targeted_matrix_preserves_only_selected_environments():
    source = plan(['src/factorlab/example.py'], targets=['tests/test_a.py', 'tests/test_b.py'])
    source['selection'] = dict(scope='targeted', targets=source['targeted_tests'], capabilities=[], matrix=[
        dict(scope='targeted', python='3.13', os='windows-latest', arch='x64', targets=['tests/test_a.py']),
        dict(scope='targeted', python='3.14', os='ubuntu-24.04', arch='arm64', targets=['tests/test_b.py']),
        dict(scope='targeted', python='3.13', os='ubuntu-24.04', arch='x64', targets=[]),
    ])
    result = build(source)
    assert result['targeted_matrix'] == [
        dict(python='3.13', os='windows-latest', arch='x64', runner='windows-latest'),
        dict(python='3.14', os='ubuntu-24.04', arch='arm64', runner='ubuntu-24.04-arm'),
    ]
    assert result['targeted']
    source['selection']['matrix'] = []
    with pytest.raises(ValueError, match='no matching'):
        build(source)


@pytest.mark.parametrize('field,value', [('python', '3.12'), ('arch', 'unknown'), ('os', 'unknown')])
def test_unsupported_targeted_environment_cannot_silently_drop_tests(field, value):
    row = dict(scope='targeted', python='3.13', os='windows-latest', arch='x64', targets=['tests/test_a.py'])
    row[field] = value
    source = plan(targets=['tests/test_a.py'])
    source['selection'] = dict(scope='targeted', targets=source['targeted_tests'], capabilities=[], matrix=[row])
    with pytest.raises(ValueError, match='unsupported targeted'):
        build(source)


def test_full_inventory_with_empty_targets_is_not_empty_selection():
    source = plan(['pyproject.toml'], current=True, package=True)
    source['selection'] = dict(scope='full', targets=[], matrix=[dict(scope='full', targets=[])], capabilities=[])
    result = build(source)
    assert result['fast'] and result['current'] and result['package']
    assert result['tasks'] == ['fast', 'current', 'package']
    assert result['execution']


def test_full_targets_are_explanatory_not_an_extra_targeted_job():
    source = plan(['pyproject.toml'], current=True, targets=['tests/test_a.py'])
    source['selection'] = dict(scope='full', targets=['tests/test_a.py'], capabilities=[], matrix=[
        dict(scope='full', python=version, os='windows-latest', arch='x64', targets=['tests/test_a.py'])
        for version in ('3.13', '3.14')])
    result = build(source)
    assert result['current'] and not result['targeted']
    assert result['targeted_matrix'] == []
    assert result['tasks'] == ['fast', 'current']
    source['selection']['matrix'].append(dict(scope='targeted', python='3.13', os='ubuntu-24.04',
                                             arch='x64', targets=['tests/test_a.py']))
    result = build(source)
    assert result['current'] and result['targeted']
    assert result['targeted_matrix'] == [dict(python='3.13', os='ubuntu-24.04', arch='x64', runner='ubuntu-24.04')]


@pytest.mark.parametrize('base_has_feature,head_has_feature', [(False, False), (False, True), (True, False), (True, True)])
@pytest.mark.parametrize('feature', ['tests/integrations/test_demo_signed_mailbox.py',
                                   'tests/integrations/test_runtime_references.py',
                                   'tests/integrations/test_runtime_preparation.py',
                                   'tests/integrations/test_release_runtime_references.py'])
def test_integrated_full_selector_routes_platform_obligation_to_real_targeted_runner(base_has_feature, head_has_feature,
                                                                                   feature):
    from tools.ci.platform_contract import POSIX_NODES, platform_scope
    from tools.ci.pr_risk import environment_selection
    from tools.ci.targeted_validation import environment_targets
    selection = environment_selection('full', [], [], ['pyproject.toml'],
                                      {feature: None} if head_has_feature else {}, False,
                                      {feature: None} if base_has_feature else {})
    source = plan(['pyproject.toml'], current=True)
    source['selection'] = selection
    result = build(source)
    required = base_has_feature or head_has_feature
    assert result['current'] and result['targeted'] is required
    assert result['targeted_matrix'] == ([dict(python='3.13', os='ubuntu-24.04', arch='x64',
                                               runner='ubuntu-24.04')] if required else [])
    if required:
        assert set(environment_targets(selection, ('3.13', 'ubuntu-24.04', 'x64'))) == platform_scope([feature], POSIX_NODES)
    with pytest.raises(ValueError, match='full environment'):
        environment_targets(selection, ('3.13', 'windows-latest', 'x64'))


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
@pytest.mark.parametrize('cancelled', [False, True])
def test_measurement_cannot_disable_pr_publisher(event, measurement, publishes, cancelled):
    workflow = yaml.load((ROOT / '.github/workflows/factorlab-pr.yml').read_text(), Loader=yaml.BaseLoader)
    assert set(workflow['on']) == {'pull_request_target', 'workflow_dispatch'}
    assert workflow['on']['workflow_dispatch']['inputs']['measurement_only']['default'] == 'false'
    expression = workflow['jobs']['merge-gate']['if'].removeprefix('${{ ').removesuffix(' }}')
    expression = expression.replace('!cancelled()', repr(not cancelled))
    expression = expression.replace('github.event_name', repr(event))
    expression = expression.replace('github.event.pull_request.draft', 'False')
    expression = expression.replace('inputs.measurement_only', repr(measurement))
    expression = expression.replace('&&', 'and').replace('!(', 'not (')
    assert eval(expression, {'__builtins__': {}}) is (publishes and not cancelled)


@pytest.mark.parametrize('draft', [True, False])
def test_draft_lifecycle_selects_lightweight_or_formal_validation(draft):
    workflow = yaml.load((ROOT / '.github/workflows/factorlab-pr.yml').read_text(), Loader=yaml.BaseLoader)
    assert {'ready_for_review', 'converted_to_draft'} <= set(workflow['on']['pull_request_target']['types'])
    for name, expected in [('draft', draft), ('risk', not draft), ('merge-gate', not draft)]:
        expression = workflow['jobs'][name]['if'].removeprefix('${{ ').removesuffix(' }}')
        expression = expression.replace('!cancelled()', 'True')
        expression = expression.replace('github.event_name', repr('pull_request_target'))
        expression = expression.replace('github.event.pull_request.draft', repr(draft))
        expression = expression.replace('inputs.measurement_only', 'False')
        expression = expression.replace('&&', ' and ').replace('||', ' or ').replace('!(', 'not (')
        expression = expression.replace('!True', 'not True').replace('!False', 'not False')
        assert eval(expression, {'__builtins__': {}}) is expected
    job = workflow['jobs']['draft']
    assert job['timeout-minutes'] == '2'
    assert not any('secrets.' in str(step) or 'pip install' in step.get('run', '') for step in job['steps'])
    commands = [step.get('run', '') for step in job['steps']]
    assert commands[-1] == 'python -I -m compileall -q candidate/src candidate/tools candidate/tests'
    assert any('trusted/tools/ci/pr_merge_ref.py' in command for command in commands[:-1])


@pytest.mark.parametrize('job_name,profile', [('fast', 'fast'), ('targeted', 'targeted'),
    ('current', 'current'), ('locking', 'locking'), ('package', 'package')])
def test_minimal_profiles_install_after_identity_without_restoring_bulk_cache(job_name, profile):
    workflow = yaml.load((ROOT / '.github/workflows/pr-validation-task.yml').read_text(), Loader=yaml.BaseLoader)
    steps = workflow['jobs'][job_name]['steps']
    commands = [step.get('run', '') for step in steps]
    verify = next(index for index, command in enumerate(commands) if 'pr_identity.py verify' in command)
    bootstrap = next(index for index, command in enumerate(commands) if 'pip install uv==0.9.5' in command)
    install = next(index for index, command in enumerate(commands)
                   if f'--profile {profile} --installer uv --install' in command)
    assert verify < bootstrap < install
    assert not any(step.get('uses', '').startswith('actions/cache') for step in steps)
    if job_name == 'package':
        assert any('build --no-isolation' in command for command in commands)
        assert any('packaging_ci.py' in command and '--uv (Get-Command uv).Source' in command
                   for command in commands)


def test_optional_jobs_and_specialties_are_part_of_single_publisher(monkeypatch):
    workflow = yaml.load((ROOT / '.github/workflows/factorlab-pr.yml').read_text(), Loader=yaml.BaseLoader)
    jobs = workflow['jobs']
    assert set(jobs) == {'draft', 'risk', 'validation', 'merge-gate'}
    assert jobs['validation']['strategy']['fail-fast'] == 'true'
    assert jobs['validation']['permissions'] == {'contents': 'read', 'actions': 'read'}
    assert jobs['validation']['strategy']['matrix']['task'] == '${{ fromJSON(needs.risk.outputs.tasks) }}'
    assert jobs['merge-gate']['needs'] == ['risk', 'validation']
    tasks = yaml.load((ROOT / '.github/workflows/pr-validation-task.yml').read_text(), Loader=yaml.BaseLoader)
    for key in ('fast', 'targeted', 'current', 'locking', 'package', 'recovery', 'grid'):
        assert tasks['jobs'][key]['if'] == "${{ inputs.task == '" + key + "' }}"
    assert tasks['jobs']['control-review']['if'] == "${{ inputs.task == 'review' }}"
    assert tasks['jobs']['control-review']['environment'] == 'ci-control-review'
    for key in ('cloud', 'recovery', 'grid'):
        assert 'secrets' not in tasks['jobs'][key]
    for capability in ('software', 'systemd', 'lightweight', 'resources', 'recovery'):
        assert tasks['jobs']['cloud']['with'][capability] == "${{ inputs.task == 'cloud-" + capability + "' }}"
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
    document = build(plan(['README.md']))
    outputs = {key: str(value).lower() for key, value in document.items() if type(value) is bool}
    outputs['tasks'] = json.dumps(document['tasks'])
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
