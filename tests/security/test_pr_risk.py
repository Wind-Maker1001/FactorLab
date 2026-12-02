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
    import json
    from pathlib import Path
    import yaml

    workflow = yaml.load((Path(__file__).resolve().parents[2] /
        '.github/workflows/factorlab-pr.yml').read_text(), Loader=yaml.BaseLoader)
    script = next(step['run'] for step in workflow['jobs']['merge-gate']['steps']
                  if step.get('shell') == 'python {0}')
    from unittest.mock import MagicMock
    import urllib.request
    response = MagicMock()
    monkeypatch.setattr(urllib.request, 'urlopen', response)
    for name, value in dict(GITHUB_API_URL='https://api.github.com',
        GITHUB_SERVER_URL='https://github.com', GITHUB_REPOSITORY='owner/repo',
        GITHUB_RUN_ID='123', STATUS_SHA='a' * 40, GH_TOKEN='test').items():
        monkeypatch.setenv(name, value)
    results = {name: {'result': 'success'} for name in (
        'risk', 'fast', 'targeted', 'control-review', 'current', 'current-coverage', 'locking', 'package')}
    results['risk']['outputs'] = dict(targeted='true', current='true', locking='true', package='true', review='true')
    for job in results:
        for status in ('failure', 'skipped', 'cancelled'):
            attack = json.loads(json.dumps(results))
            attack[job]['result'] = status
            monkeypatch.setenv('RESULTS', json.dumps(attack))
            with pytest.raises(SystemExit) as exc:
                exec(compile(script, '<merge-gate>', 'exec'), {})
            assert exc.value.code
            assert json.loads(response.call_args.args[0].data)['state'] == 'failure'
    assert 'targeted' in workflow['jobs']['merge-gate']['needs']
    for job in ('fast', 'targeted', 'current', 'current-coverage'):
        attack = {key: value for key, value in results.items() if key != job}
        monkeypatch.setenv('RESULTS', json.dumps(attack))
        with pytest.raises(SystemExit) as exc:
            exec(compile(script, '<merge-gate>', 'exec'), {})
        assert exc.value.code
    for invalid in ({}, dict(current='false', locking='false', package='false', review='unknown')):
        attack = dict(results, risk=dict(result='success', outputs=invalid))
        monkeypatch.setenv('RESULTS', json.dumps(attack))
        with pytest.raises(SystemExit) as exc:
            exec(compile(script, '<merge-gate>', 'exec'), {})
        assert exc.value.code
    for low_risk in (False, True):
        passing = json.loads(json.dumps(results))
        if low_risk:
            passing['risk']['outputs'] = dict.fromkeys(('current', 'locking', 'package', 'review'), 'false')
            passing['risk']['outputs']['targeted'] = 'false'
            passing['targeted']['result'] = 'skipped'
            for job in ('control-review', 'current', 'current-coverage', 'locking', 'package'):
                passing[job]['result'] = 'skipped'
        monkeypatch.setenv('RESULTS', json.dumps(passing))
        with pytest.raises(SystemExit) as exc:
            exec(compile(script, '<merge-gate>', 'exec'), {})
        assert not exc.value.code
        assert json.loads(response.call_args.args[0].data)['state'] == 'success'


@pytest.mark.parametrize('rows', [[], [
    dict(scope='full', targets=['tests/full.py'], python='3.13', os='windows-latest', arch='x64'),
    dict(scope='targeted', targets=[], python='3.14', os='ubuntu-latest', arch='x64'),
], [
    dict(scope='full', targets=['tests/full.py'], python='3.13', os='windows-latest', arch='x64'),
    dict(scope='targeted', targets=['tests/local.py::test_case'], python='3.14', os='ubuntu-latest', arch='x64'),
    dict(scope='targeted', targets=['tests/windows.py'], python='3.13', os='windows-latest', arch='x64'),
]])
def test_targeted_routes_only_nonempty_targeted_environments(monkeypatch, tmp_path, rows):
    import json
    from pathlib import Path
    import yaml

    workflow = yaml.load((Path(__file__).resolve().parents[2] /
        '.github/workflows/factorlab-pr.yml').read_text(), Loader=yaml.BaseLoader)
    script = next(step['run'] for step in workflow['jobs']['risk']['steps']
                  if step.get('id') == 'targeted')
    (tmp_path / 'risk.json').write_text(json.dumps({'selection': {'matrix': rows}}))
    output = tmp_path / 'output'
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('GITHUB_OUTPUT', str(output))
    exec(compile(script, '<targeted-routing>', 'exec'), {})
    values = dict(line.split('=', 1) for line in output.read_text().splitlines())
    expected = [row for row in rows if row['scope'] == 'targeted' and row['targets']]
    assert values['required'] == str(bool(expected)).lower()
    assert json.loads(values['matrix']) == {'include': expected}


def test_targeted_consumes_trusted_plan_and_runner():
    from pathlib import Path
    import yaml
    workflow = yaml.load((Path(__file__).resolve().parents[2] /
        '.github/workflows/factorlab-pr.yml').read_text(), Loader=yaml.BaseLoader)
    job = workflow['jobs']['targeted']
    assert job['needs'] == 'risk'
    assert job['if'] == "${{ needs.risk.outputs.targeted == 'true' }}"
    assert job['strategy'] == {
        'fail-fast': 'false', 'matrix': '${{ fromJSON(needs.risk.outputs.targeted_matrix) }}'}
    assert job['runs-on'] == '${{ matrix.os }}'
    assert job['defaults']['run']['shell'] == 'pwsh'
    assert '${{ matrix.os }}' in job['name']
    cache = next(step['with'] for step in job['steps']
                 if step.get('uses', '').startswith('actions/cache/restore@'))
    assert cache['path'] == "${{ runner.os == 'Windows' && '~/AppData/Local/pip/Cache' || '~/.cache/pip' }}"
    assert 'factorlab-pip-${{ runner.os }}-${{ matrix.python }}-' in cache['key']
    artifacts = [step['with']['name'] for step in job['steps']
                 if step.get('uses', '').startswith('actions/upload-artifact@')]
    assert artifacts == ['targeted-pr-receipts-${{ matrix.python }}-${{ matrix.os }}-${{ matrix.arch }}']
    assert 'targeted' in workflow['jobs']['merge-gate']['needs']
    assert any(step.get('with', {}).get('name') == 'pr-risk' and
               step.get('uses', '').startswith('actions/download-artifact@') for step in job['steps'])
    targeted_step = next(step for step in job['steps'] if '--suite targeted' in step.get('run', ''))
    assert targeted_step['env'] == {
        'VALIDATION_SUBJECT': '${{ needs.risk.outputs.subject }}',
        'RISK_SHA256': '${{ needs.risk.outputs.risk_sha256 }}'}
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



def test_pr_shards_and_coverage_use_one_trusted_subject():
    from pathlib import Path
    import yaml
    workflow = yaml.load((Path(__file__).resolve().parents[2] /
        '.github/workflows/factorlab-pr.yml').read_text(), Loader=yaml.BaseLoader)
    jobs = workflow['jobs']
    current = jobs['current']
    assert current['strategy'] == dict(**{'fail-fast': 'false'},
                                      matrix=dict(python=['3.13', '3.14'],
                                                  shard='${{ fromJSON(needs.risk.outputs.shards) }}'))
    assert current['if'] == "needs.risk.outputs.current == 'true'"
    assert any('--suite current --shard ${{ matrix.shard }}' in step.get('run', '')
               for step in current['steps'])
    for name in ('fast', 'current', 'locking', 'package'):
        checkout = jobs[name]['steps'][0]
        assert checkout['with']['ref'] == '${{ github.event.pull_request.base.sha || github.sha }}'
        assert checkout['with']['path'] == 'candidate'
        reconstruction = next(step for step in jobs[name]['steps']
                              if 'pr_merge_ref.py' in step.get('run', ''))
        assert reconstruction['env']['VALIDATION_SUBJECT'] == '${{ needs.risk.outputs.subject }}'
        assert '--expected-subject "$VALIDATION_SUBJECT"' in reconstruction['run']
        assert checkout['with']['persist-credentials'] == 'false'
    artifact = current['steps'][-1]['with']
    assert artifact['name'] == 'extended-${{ matrix.python }}-shard-${{ matrix.shard }}'
    assert 'local-ci/extended/*/execution.json' in artifact['path']
    assert 'local-ci/extended/*/dependencies.txt' in artifact['path']
    coverage = jobs['current-coverage']
    assert coverage['needs'] == ['risk', 'current']
    assert 'always()' in coverage['if'] and "needs.risk.outputs.current == 'true'" in coverage['if']
    assert coverage['steps'][0]['with']['ref'] == '${{ github.event.pull_request.base.sha || github.sha }}'
    assert any('test "$RESULT" = success' in step.get('run', '') for step in coverage['steps'])
    aggregate = next(step['run'] for step in coverage['steps'] if '--pr-shards' in step.get('run', ''))
    assert 'for version in 3.13 3.14' in aggregate
    assert 'for ((shard=0; shard<SHARD_COUNT; shard++))' in aggregate
    assert '--shard-count "$SHARD_COUNT"' in aggregate
    for flag in ('subject-sha', 'pr-head-sha', 'trusted-base-sha', 'event-sha', 'run-id', 'run-attempt'):
        assert '--' + flag in aggregate
    gate = jobs['merge-gate']
    assert 'current-coverage' in gate['needs'] and gate['if'] == 'always()'
    assert gate['environment'] == 'ci-merge-publisher'
    assert any('test "$APP_ID" = 5670895' in step.get('run', '') for step in gate['steps'])
    assert jobs['control-review']['environment'] == 'ci-control-review'
    assert 'pull_request_target' in workflow['on']
    for job in jobs.values():
        assert 'continue-on-error' not in job
        assert all('continue-on-error' not in step for step in job.get('steps', []))


def test_full_retains_real_legacy_failure_and_release_block():
    from pathlib import Path
    import yaml

    root = Path(__file__).resolve().parents[2]
    full = yaml.load((root / '.github/workflows/factorlab-full.yml').read_text(), Loader=yaml.BaseLoader)
    assert {'workflow_dispatch', 'workflow_call', 'schedule', 'push'} <= set(full['on'])
    assert 'legacy' in full['jobs']['release-gate']['needs']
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
    assert full['jobs']['current-coverage']['if'] == 'always()'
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

