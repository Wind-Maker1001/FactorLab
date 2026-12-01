"""Trusted workflow and risk identity integration contracts."""
import pytest


def test_risk_cli_loads_platform_contract_in_isolated_mode(tmp_path):
    from pathlib import Path
    import subprocess
    import sys

    script = Path(__file__).resolve().parents[2] / 'tools/ci/pr_risk.py'
    subprocess.run([sys.executable, '-I', str(script), '--help'],
                   cwd=tmp_path, capture_output=True, text=True, check=True)


def test_merge_gate_rejects_failures_and_missing_extensions(monkeypatch):
    import copy
    import json
    from pathlib import Path
    from unittest.mock import MagicMock
    import yaml
    from tools.ci.workflow_plan import build
    workflow = yaml.load((Path(__file__).resolve().parents[2] /
        '.github/workflows/factorlab-pr.yml').read_text(), Loader=yaml.BaseLoader)
    script = next(step['run'] for step in workflow['jobs']['merge-gate']['steps']
                  if step.get('shell') == 'python {0}')
    response = MagicMock()
    monkeypatch.setattr('urllib.request.urlopen', response)
    for name, value in dict(GITHUB_API_URL='https://api.github.com',
        GITHUB_SERVER_URL='https://github.com', GITHUB_REPOSITORY='owner/repo',
        GITHUB_RUN_ID='123', STATUS_SHA='a' * 40, GH_TOKEN='test').items():
        monkeypatch.setenv(name, value)
    document = build(dict(schema='FACTORLAB_PR_RISK_V2', current=True, locking=True,
        package=True, review=True, files=['src/factorlab/strategies/grid.py',
        'src/factorlab/integrations/alpaca/storage.py'], affected=[],
        targeted_tests=['tests/test_example.py'],
        selection=dict(scope='full', targets=['tests/test_example.py'],
            matrix=[dict(scope='targeted', python='3.13', os='ubuntu-24.04', arch='x64',
                         targets=['tests/test_example.py'])],
            capabilities=['cloud-software', 'arm64-recovery', 'grid-economics'])))
    outputs = {key: str(value).lower() for key, value in document.items() if type(value) is bool}
    outputs['tasks'] = json.dumps(document['tasks'])
    results = dict(risk=dict(result='success', outputs=outputs), validation=dict(result='success'))
    def publish(data, fails):
        monkeypatch.setenv('RESULTS', json.dumps(data))
        with pytest.raises(SystemExit) as exc:
            exec(compile(script, '<merge-gate>', 'exec'), {})
        assert bool(exc.value.code) is fails
        assert json.loads(response.call_args.args[0].data)['state'] == ('failure' if fails else 'success')
    publish(results, False)
    for job in results:
        for status in ('failure', 'skipped', 'cancelled'):
            attack = copy.deepcopy(results)
            attack[job]['result'] = status
            publish(attack, True)
    publish(dict(risk=results['risk']), True)
    for removed in document['tasks']:
        attack = copy.deepcopy(results)
        attack['risk']['outputs']['tasks'] = json.dumps([task for task in document['tasks'] if task != removed])
        publish(attack, True)
    for invalid in ('null', '{}', '[]', '["unknown"]', 'malformed'):
        attack = copy.deepcopy(results)
        attack['risk']['outputs']['tasks'] = invalid
        publish(attack, True)
    for flag in outputs:
        attack = copy.deepcopy(results)
        del attack['risk']['outputs'][flag]
        publish(attack, True)


def test_targeted_consumes_trusted_plan_and_runner():
    from pathlib import Path
    import yaml
    workflow = yaml.load((Path(__file__).resolve().parents[2] /
        '.github/workflows/pr-validation-task.yml').read_text(), Loader=yaml.BaseLoader)
    job = workflow['jobs']['targeted']
    assert 'needs' not in job
    assert job['if'] == "${{ inputs.task == 'targeted' }}"
    assert job['strategy'] == {
        'fail-fast': 'true', 'matrix': {'include': '${{ fromJSON(inputs.targeted_matrix) }}'}}
    assert job['runs-on'] == '${{ matrix.runner }}'
    assert job['defaults']['run']['shell'] == 'pwsh'
    assert '${{ matrix.os }}' in job['name']
    assert not any(step.get('uses', '').startswith('actions/cache') for step in job['steps'])
    assert any('--profile targeted --installer uv --install' in step.get('run', '')
               for step in job['steps'])
    artifacts = [step['with']['name'] for step in job['steps']
                 if step.get('uses', '').startswith('actions/upload-artifact@')]
    assert artifacts == ['targeted-pr-receipts-${{ matrix.python }}-${{ matrix.os }}-${{ matrix.arch }}']
    assert any(step.get('with', {}).get('name') == 'pr-risk' and
               step.get('uses', '').startswith('actions/download-artifact@') for step in job['steps'])
    targeted_step = next(step for step in job['steps'] if '--suite targeted' in step.get('run', ''))
    assert targeted_step['env'] == {
        'VALIDATION_SUBJECT': '${{ inputs.subject }}',
        'RISK_SHA256': '${{ inputs.risk_sha256 }}'}
    targeted = targeted_step['run']
    assert '--suite targeted --output local-ci/pr' in targeted
    assert 'python -I ../trusted/tools/ci/integration_checks.py' in targeted
    assert '--risk-plan ../trusted-risk/risk.json' in targeted
    assert any('execution.json' in step.get('with', {}).get('path', '') for step in job['steps'])


@pytest.mark.parametrize('parents,is_pr,subject,passes', [
    ('base head', 'true', 'merge', True),
    ('other head', 'true', 'merge', False),
    ('base other', 'true', 'merge', False),
    ('base head extra', 'true', 'merge', False),
    ('', 'false', 'head', True),
    ('', 'false', 'other', False),
])
def test_risk_binds_exact_event_parents(monkeypatch, tmp_path, parents, is_pr, subject, passes):
    from tools.ci import pr_identity
    monkeypatch.setattr(pr_identity, 'git',
                        lambda repository, *args: subject if args[0] == 'rev-parse' else parents)
    expected = dict(pr=47 if is_pr == 'true' else None, base='base', pr_head='head')
    if passes:
        assert pr_identity.subject(tmp_path, expected) == subject
    else:
        with pytest.raises(ValueError):
            pr_identity.subject(tmp_path, expected)



def aggregate_download_count(job):
    return sum(step.get('run', '').count('gh run download') for step in job['steps'])


def test_pr_shards_and_coverage_use_one_trusted_subject():
    from pathlib import Path
    import yaml
    workflow = yaml.load((Path(__file__).resolve().parents[2] /
        '.github/workflows/pr-validation-task.yml').read_text(), Loader=yaml.BaseLoader)
    jobs = workflow['jobs']
    current = jobs['current']
    assert current['strategy'] == dict(**{'fail-fast': 'true'},
                                      matrix=dict(python=['3.13', '3.14'],
                                                  shard='${{ fromJSON(inputs.shards) }}'))
    assert current['if'] == "${{ inputs.task == 'current' }}"
    assert any('--suite current --shard ${{ matrix.shard }}' in step.get('run', '')
               for step in current['steps'])
    for name in ('fast', 'current', 'locking', 'package'):
        checkout = jobs[name]['steps'][0]
        assert checkout['with']['ref'] == '${{ inputs.trusted_base }}'
        assert checkout['with']['path'] == 'candidate'
        reconstruction = next(step for step in jobs[name]['steps']
                              if 'pr_merge_ref.py' in step.get('run', ''))
        assert reconstruction['env']['VALIDATION_SUBJECT'] == '${{ inputs.subject }}'
        assert '--expected-subject "$VALIDATION_SUBJECT"' in reconstruction['run']
        assert checkout['with']['persist-credentials'] == 'false'
    artifact = current['steps'][-1]['with']
    assert artifact['name'] == 'extended-${{ matrix.python }}-shard-${{ matrix.shard }}'
    assert 'local-ci/extended/*/execution.json' in artifact['path']
    assert 'local-ci/extended/*/dependencies.txt' in artifact['path']
    coverage = jobs['current-coverage']
    assert coverage['needs'] == 'current'
    assert "needs.current.result == 'success'" in coverage['if']
    assert "inputs.task == 'current'" in coverage['if']
    assert aggregate_download_count(coverage) == 1
    assert coverage['steps'][0]['with']['ref'] == '${{ inputs.trusted_base }}'
    assert any('test "$RESULT" = success' in step.get('run', '') for step in coverage['steps'])
    aggregate = next(step['run'] for step in coverage['steps'] if '--pr-shards' in step.get('run', ''))
    assert 'for version in 3.13 3.14' in aggregate
    assert 'for ((shard=0; shard<SHARD_COUNT; shard++))' in aggregate
    assert '--shard-count "$SHARD_COUNT"' in aggregate
    for flag in ('subject-sha', 'pr-head-sha', 'trusted-base-sha', 'event-sha', 'run-id', 'run-attempt'):
        assert '--' + flag in aggregate
    main = yaml.load((Path(__file__).resolve().parents[2] /
        '.github/workflows/factorlab-pr.yml').read_text(), Loader=yaml.BaseLoader)
    gate = main['jobs']['merge-gate']
    assert gate['needs'] == ['risk', 'validation'] and '!cancelled()' in gate['if']
    assert "github.event_name == 'workflow_dispatch' && inputs.measurement_only" in gate['if']
    assert gate['environment'] == 'ci-merge-publisher'
    assert any('test "$APP_ID" = 5670895' in step.get('run', '') for step in gate['steps'])
    assert jobs['control-review']['environment'] == 'ci-control-review'
    assert 'pull_request_target' in main['on']
    assert main['jobs']['validation']['strategy']['fail-fast'] == 'true'
    for job in jobs.values():
        assert 'continue-on-error' not in job
        assert all('continue-on-error' not in step for step in job.get('steps', []))


def test_full_isolates_historical_diagnostics_from_release_acceptance():
    from pathlib import Path
    import yaml

    root = Path(__file__).resolve().parents[2]
    full = yaml.load((root / '.github/workflows/factorlab-full.yml').read_text(), Loader=yaml.BaseLoader)
    assert {'workflow_dispatch', 'workflow_call', 'schedule', 'push'} <= set(full['on'])
    for name in ('legacy', 'lock-diagnostics', 'validation-v2-review'):
        assert name not in full['jobs']['release-gate']['needs']
        assert 'inputs.historical_diagnostics == true' in full['jobs'][name]['if']
    assert {'cloud', 'recovery', 'grid'} <= set(full['jobs']['release-gate']['needs'])
    for job in full['jobs'].values():
        assert 'continue-on-error' not in job
        for step in job.get('steps', []):
            assert 'continue-on-error' not in step
    assert any('--suite historical' in s.get('run', '') for s in full['jobs']['legacy']['steps'])
    assert any('--historical-only' in s.get('run', '') for s in full['jobs']['validation-v2-review']['steps'])
    assert full['jobs']['incremental']['strategy']['matrix'] == {
        'python': ['3.14', '3.13'], 'shard': ['0', '1', '2']}
    assert full['jobs']['incremental']['strategy']['fail-fast'] == 'false'
    assert 'current-coverage' in full['jobs']['release-gate']['needs']
    assert "needs.incremental.result == 'success'" in full['jobs']['current-coverage']['if']
    assert aggregate_download_count(full['jobs']['current-coverage']) == 1
    assert full['jobs']['current-coverage']['needs'] == 'incremental'
    assert any('test "$RESULT" = success' in s.get('run', '')
               for s in full['jobs']['current-coverage']['steps'])


def test_full_release_gate_refuses_every_non_success(monkeypatch):
    from pathlib import Path
    import json
    import yaml
    full = yaml.load((Path(__file__).resolve().parents[2] /
        '.github/workflows/factorlab-full.yml').read_text(), Loader=yaml.BaseLoader)
    gate = full['jobs']['release-gate']
    results = {job: {'result': 'success'} for job in gate['needs']}
    for job in results:
        for status in ('failure', 'skipped', 'cancelled'):
            attack = dict(results, **{job: {'result': status}})
            monkeypatch.setenv('RESULTS', json.dumps(attack))
            with pytest.raises(SystemExit) as exc:
                exec(compile(gate['steps'][0]['run'], '<full-release-gate>', 'exec'), {})
            assert exc.value.code

