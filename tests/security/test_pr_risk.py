"""Conservative selection and mandatory extension failure propagation."""
import pytest
from tools.ci.pr_risk import FLAGS, affected_consumers, classify, contents, git, graph, select, tree


@pytest.mark.parametrize('path', ['docs/validation/new/REPORT.md',
    'docs/validation/new/result.json', 'docs/validation/new/result.csv'])
def test_inert_report_additions_remain_fast(tmp_path, path):
    base = init_repo(tmp_path)
    write(tmp_path, path, '{}')
    result = select(tmp_path, base, commit(tmp_path))
    assert not any(result[key] for key in FLAGS)


def write(root, path, text):
    destination = root / path
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(text, encoding='utf-8')


def commit(root):
    git(root, 'add', '.')
    git(root, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
        'commit', '-qm', 'fixture')
    return git(root, 'rev-parse', 'HEAD').decode().strip()


def init_repo(root):
    git(root, 'init', '-q')
    write(root, 'README.md', 'fixture')
    return commit(root)


@pytest.mark.parametrize('consumer,source,high', [
    ('tests/evidence/test_audit.py', 'import audit\ndef test_audit(): assert audit.VALUE == 1\n', False),
    ('src/factorlab/data/admission.py', 'from tools.data import audit\n', True),
    ('.github/workflows/audit.yml', 'run: python tools/data/audit.py\n', True),
    ('config/pipeline.yaml', 'entry: tools/data/audit.py\n', True),
])
def test_new_research_tool_requires_tests_and_no_sensitive_consumers(tmp_path, consumer, source, high):
    base = init_repo(tmp_path)
    write(tmp_path, 'tools/data/audit.py', 'VALUE = 1\n')
    write(tmp_path, 'tests/evidence/test_audit.py', 'import audit\ndef test_audit(): assert audit.VALUE == 1\n')
    write(tmp_path, consumer, source)
    result = select(tmp_path, base, commit(tmp_path))
    assert result['current'] is high
    assert 'tests/evidence/test_audit.py' in result['targeted_tests']


@pytest.mark.parametrize('mode', ['dynamic', 'untested', 'executable', 'deleted', 'symlink'])
def test_unproven_or_structural_changes_escalate(tmp_path, mode):
    init_repo(tmp_path)
    write(tmp_path, 'tools/data/audit.py', 'VALUE = 1\n')
    write(tmp_path, 'tests/evidence/test_audit.py', 'import audit\ndef test_audit(): pass\n')
    base = commit(tmp_path)
    if mode == 'deleted':
        (tmp_path / 'tools/data/audit.py').unlink()
    elif mode == 'executable':
        git(tmp_path, 'update-index', '--chmod=+x', 'tools/data/audit.py')
        git(tmp_path, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'mode')
    elif mode == 'symlink':
        oid = git(tmp_path, 'rev-parse', 'HEAD:README.md').decode().strip()
        git(tmp_path, 'update-index', '--add', '--cacheinfo', '120000,' + oid + ',tools/data/link.py')
        git(tmp_path, '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'link')
    elif mode == 'dynamic':
        write(tmp_path, 'tools/data/audit.py', 'import importlib\nimportlib.import_module(input())\n')
    else:
        write(tmp_path, 'tools/data/unknown.py', 'VALUE = 1\n')
    head = 'HEAD' if mode in ('executable', 'symlink') else commit(tmp_path)
    result = select(tmp_path, base, head)
    assert result['current'] and result['locking']


@pytest.mark.parametrize('state', ['absent', 'added', 'present', 'deleted'])
def test_current_requires_posix_target_from_either_revision(tmp_path, state):
    init_repo(tmp_path)
    path = 'tests/integrations/test_demo_signed_mailbox.py'
    if state in ('present', 'deleted'):
        write(tmp_path, path, 'def test_mailbox(): pass\n')
    write(tmp_path, 'tools/ci/control.py', 'VALUE = 1\n')
    base = commit(tmp_path)
    if state == 'added':
        write(tmp_path, path, 'def test_mailbox(): pass\n')
    elif state == 'deleted':
        (tmp_path / path).unlink()
    write(tmp_path, 'tools/ci/control.py', 'VALUE = 2\n')
    result = select(tmp_path, base, commit(tmp_path))
    assert result['current']
    assert (path in result['targeted_tests']) == (state != 'absent')


def test_removed_base_consumer_and_rename_do_not_hide_risk(tmp_path):
    init_repo(tmp_path)
    write(tmp_path, 'src/factorlab/factors/a.py', 'VALUE = 1\n')
    write(tmp_path, 'src/factorlab/data/admission.py', 'from factorlab.factors.a import VALUE\n')
    base = commit(tmp_path)
    write(tmp_path, 'src/factorlab/data/admission.py', '')
    (tmp_path / 'src/factorlab/factors/a.py').rename(tmp_path / 'src/factorlab/factors/b.py')
    result = select(tmp_path, base, commit(tmp_path))
    assert result['current'] and result['locking']


@pytest.mark.parametrize('reference', [
    'import importlib\nimportlib.import_module(input())\n',
    'PATH = "tools/data/*.py"\n',
])
def test_unresolved_formal_loader_and_scoped_glob_escalate(tmp_path, reference):
    init_repo(tmp_path)
    write(tmp_path, 'src/factorlab/cli.py', reference)
    base = commit(tmp_path)
    write(tmp_path, 'tools/data/audit.py', 'VALUE = 1\n')
    write(tmp_path, 'tests/evidence/test_audit.py', 'import audit\ndef test_audit(): pass\n')
    assert select(tmp_path, base, commit(tmp_path))['current']


def test_plain_file_inventory_is_not_an_executable_consumer(tmp_path):
    init_repo(tmp_path)
    write(tmp_path, 'docs/validation/source-list.json', '["tests/evidence/verify.py"]')
    write(tmp_path, 'tools/ci/verify.py', 'INPUT = "docs/validation/source-list.json"\n')
    write(tmp_path, 'tests/evidence/verify.py', 'INPUT = "targeted-tests.xml"\n')
    base = commit(tmp_path)
    write(tmp_path, 'docs/validation/new/targeted-tests.xml', '<testsuites/>')
    write(tmp_path, 'tools/data/audit.py', 'VALUE = 1\n')
    write(tmp_path, 'tests/evidence/test_audit.py', 'import audit\ndef test_audit(): pass\n')
    result = select(tmp_path, base, commit(tmp_path))
    assert not any(result[k] for k in FLAGS)


@pytest.mark.parametrize('source,high', [
    ('from pathlib import Path\nPath("README.md").write_text("generated")\n', False),
    ('from pathlib import Path as P\n(P("output") / "README.md").write_bytes(b"generated")\n', False),
    ('from pathlib import Path\ndef publish(output): return _write(Path(output))\n'
     'def _write(output): (output / "README.md").write_text("generated")\n', True),
    ('from pathlib import Path\nPath("README.md").read_text()\n', True),
    ('from pathlib import Path\nPath("README.md").write_text(Path("README.md").read_text())\n', True),
    ('from pathlib import Path\nPath("generated.txt").write_text("README.md")\n', True),
    ('def publish(output): (output / "README.md").write_text("generated")\n', True),
    ('from pathlib import Path\ndef publish(output): return _write(output)\n'
     'def _write(output): (output / "README.md").write_text("generated")\n', True),
    ('from pathlib import Path\ndef publish(output): return _write(Path(output))\n'
     'def _write(output): (output / "README.md").write_text("generated")\n'
     'callback = _write\n', True),
    ('from pathlib import Path\ndef publish(output): return _write(Path(output))\n'
     'def _write(output):\n output = custom()\n (output / "README.md").write_text("generated")\n', True),
    ('from pathlib import Path\ndef publish(Path): Path("README.md").write_text("generated")\n', True),
    ('from custom import Path\nPath("README.md").write_text("generated")\n', True),
    ('from pathlib import Path\nPath(mapping["README.md"]).write_text("generated")\n', True),
    ('from pathlib import Path\nPath(load("README.md")).write_text("generated")\n', True),
    ('from pathlib import Path\nfrom custom import *\nPath("README.md").write_text("generated")\n', True),
    ('from pathlib import Path\ntry: pass\nexcept Exception as Path:\n Path("README.md").write_text("generated")\n', True),
    ('from pathlib import Path\nmatch value:\n case Path:\n  Path("README.md").write_text("generated")\n', True),
    ('from pathlib import Path\nmutate(Path)\nPath("README.md").write_text("generated")\n', True),
    ('def check(path):\n if path.name == "README.md": return path.read_text()\n', True),
])
def test_only_proven_pathlib_outputs_are_not_inputs(tmp_path, source, high):
    init_repo(tmp_path)
    write(tmp_path, 'tools/ci/consumer.py', source)
    base = commit(tmp_path)
    changed = 'docs/validation/new/README.md'
    write(tmp_path, changed, 'research report')
    result = select(tmp_path, base, commit(tmp_path))
    assert all(result[key] is high for key in FLAGS)
    assert ('tools/ci/consumer.py' in result['affected']) is high


@pytest.mark.parametrize('literal,expected', [
    ('prefix docs/validation/a/input.json suffix', {'docs/validation/a/input.json', 'x.py'}),
    ('input.json', {'docs/validation/a/input.json', 'docs/validation/b/input.json'}),
    ('factorlab.factors.alpha', {'src/factorlab/factors/alpha.py'}),
    ('docs/validation/*/input.json', {'docs/validation/a/input.json', 'docs/validation/b/input.json'}),
    ('*/input.json', set()),
    ('docs/validation/[ab]/input.json', set()),
    ('docs/validation/?/input.json', {'docs/validation/a/input.json', 'docs/validation/b/input.json'}),
    ('x.py', {'x.py'}),
])
def test_literal_consumer_matching_preserves_all_reference_forms(literal, expected):
    names = ['docs/validation/a/input.json', 'docs/validation/b/input.json',
             'src/factorlab/factors/alpha.py', 'x.py']
    consumers, uncertain = graph({'tools/ci/read.py': 'INPUT = ' + repr(literal)}, names)
    assert consumers == {name: {'tools/ci/read.py'} for name in expected}
    assert uncertain == {}


def test_inert_document_payloads_are_not_read_but_python_consumers_remain(tmp_path):
    init_repo(tmp_path)
    evidence = 'docs/validation/history.json'
    consumer = 'docs/validation/verify.py'
    write(tmp_path, evidence, '{}')
    write(tmp_path, consumer, 'INPUT = ' + repr(evidence))
    revision = commit(tmp_path)
    entries = tree(tmp_path, revision)
    texts = contents(tmp_path, entries)
    assert evidence not in texts
    assert consumer in texts
    consumers, _ = graph(texts, entries)
    assert consumers[evidence] == {consumer}


def test_repeated_patterns_preserve_each_consumer_and_union_matches():
    names = ['docs/a/input.json', 'docs/b/input.json', 'docs/a/result.csv']
    texts = {
        'tools/first.py': 'INPUTS = ["docs/*/input.json", "docs/a/*"]',
        'tools/second.py': 'INPUTS = ["docs/*/input.json"]',
    }
    consumers, _ = graph(texts, names)
    assert consumers == {
        'docs/a/input.json': {'tools/first.py', 'tools/second.py'},
        'docs/b/input.json': {'tools/first.py', 'tools/second.py'},
        'docs/a/result.csv': {'tools/first.py'},
    }


def test_inert_evidence_still_has_runtime_consumers_and_dynamic_analysis():
    evidence = 'docs/validation/history.json'
    loader = 'src/factorlab/loader.py'
    texts = {evidence: '["src/factorlab/loader.py"]',
             loader: 'import runpy\nrunpy.run_path(resolve())\nINPUT = ' + repr(evidence)}
    consumers, uncertain = graph(texts, texts)
    assert consumers == {evidence: {loader}}
    assert uncertain == {loader: ['run_path']}


def test_output_exclusion_does_not_hide_dynamic_execution(tmp_path):
    init_repo(tmp_path)
    write(tmp_path, 'src/factorlab/cli.py', 'import importlib\nimportlib.import_module(input())\n')
    base = commit(tmp_path)
    write(tmp_path, 'tools/data/audit.py',
          'from pathlib import Path\nPath("README.md").write_text("generated")\n')
    write(tmp_path, 'tests/evidence/test_audit.py', 'import audit\ndef test_audit(): pass\n')
    result = select(tmp_path, base, commit(tmp_path))
    assert result['current'] and result['locking']
    assert any(reason['rule'] == 'unresolved-formal-loader' for reason in result['reasons']['current'])


def test_modified_factor_selects_actual_test_consumer(tmp_path):
    init_repo(tmp_path)
    write(tmp_path, 'src/factorlab/factors/momentum.py', 'VALUE = 1\n')
    write(tmp_path, 'tests/research/test_momentum.py', 'from factorlab.factors.momentum import VALUE\n')
    base = commit(tmp_path)
    write(tmp_path, 'src/factorlab/factors/momentum.py', 'VALUE = 2\n')
    result = select(tmp_path, base, commit(tmp_path))
    assert not result['current']
    assert result['targeted_tests'] == ['tests/research/test_momentum.py']


@pytest.mark.parametrize('module,extended', [('momentum', False), ('registry', True)])
def test_reviewed_demo_loader_does_not_taint_unrelated_factor(tmp_path, module, extended):
    init_repo(tmp_path)
    write(tmp_path, 'src/factorlab/demo.py', 'import importlib\nimportlib.import_module(namespace + "." + name)\n')
    source = 'src/factorlab/factors/' + module + '.py'
    write(tmp_path, source, 'VALUE = 1\n')
    write(tmp_path, 'tests/research/test_factor.py', 'from factorlab.factors.' + module + ' import VALUE\n')
    base = commit(tmp_path)
    write(tmp_path, source, 'VALUE = 2\n')
    assert select(tmp_path, base, commit(tmp_path))['current'] is extended


def test_test_plugin_registration_is_control_plane(tmp_path):
    base = init_repo(tmp_path)
    write(tmp_path, 'tests/evidence/test_audit.py', 'pytest_plugins = ["malicious"]\n')
    result = select(tmp_path, base, commit(tmp_path))
    assert all(result[k] for k in FLAGS)


@pytest.mark.parametrize('path', ['docs/validation/x:stream.md', 'tools/data/../audit.py',
                                  'tests/evidence/test_bad.py::test_one'])
def test_noncanonical_paths_cannot_lower_risk(path):
    assert classify([path])['current']


def test_dependency_changes_do_not_request_control_approval():
    result = classify(['requirements/dev.txt'])
    assert result['current'] and result['package']
    assert not result['review']


def test_trade_execution_requires_locks():
    result = classify(['src/factorlab/backtest/execution.py'])
    assert result['current'] and result['locking']


@pytest.mark.parametrize('path', [
    'src/factorlab/data/adjustment/engine.py',
    'src/factorlab/data/admission.py',
    'src/factorlab/universe/event_evidence.py',
    'src/factorlab/forward/_windows_lock.py',
    'src/factorlab/unknown/new_module.py',
    'unclassified-input.json',
])
def test_unknown_or_sensitive_changes_require_full_software_and_locks(path):
    result = classify([path])
    assert result['current'] and result['locking']


@pytest.mark.parametrize('path', [
    '.github/workflows/factorlab-pr.yml', 'tools/ci/pr_risk.py',
    'tests/security/test_independent_controls.py',
    'pyproject.toml', 'pytest.ini', 'conftest.py', 'somewhere/conftest.py',
])
def test_control_changes_cannot_approve_themselves(path):
    result = classify([path])
    assert result['current'] and result['package'] and result['review']


def test_safe_documentation_does_not_mask_sensitive_change():
    assert classify(['docs/user/guide.md', 'src/factorlab/data/admission.py'])['current']


def test_covered_core_still_runs_mandatory_incremental_suites():
    result = classify(['src/factorlab/factors/momentum.py'])
    assert not result['current']
    assert not result['review']


def test_cross_module_consumers_force_conservative_extension(tmp_path):
    root = tmp_path / 'src/factorlab'
    (root / 'models').mkdir(parents=True)
    (root / 'data').mkdir()
    (root / 'models/base.py').write_text('class Model: pass\n')
    (root / 'data/admission.py').write_text('from ..models.base import Model\n')
    affected = affected_consumers(tmp_path, ['src/factorlab/models/base.py'])
    assert 'src/factorlab/data/admission.py' in affected
    assert classify(affected)['current']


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
        targeted_tests=['tests/test_example.py']))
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
    cache = next(step['with'] for step in job['steps']
                 if step.get('uses', '').startswith('actions/cache/restore@'))
    assert cache['path'] == "${{ runner.os == 'Windows' && '~/AppData/Local/pip/Cache' || '~/.cache/pip' }}"
    assert 'factorlab-pip-${{ runner.os }}-${{ matrix.python }}-' in cache['key']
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

