"""A software coverage checker must refuse lost tests and disguised historical failures."""
import copy
import pytest
import xml.etree.ElementTree as ET
import json
import subprocess
import sys
from types import SimpleNamespace
from tools.ci import sharding, validation_layers, current_validation
from tools.ci.validation_v2 import compare, comparison_pass, outcomes


def timings_v1(weights):
    return dict(schema='FACTORLAB_MEASURED_MODULE_TIMINGS_V1', module_seconds=weights,
                source_run='https://example.test/runs/1', source_artifact='extended-3.13',
                subject_sha='measured', python='3.13.0', test_count=4)


@pytest.fixture
def evidence():
    nodes = ['software-%04d' % i for i in range(4157)]
    current = {n:'PASS' for n in nodes}
    history = {'archive':'ERROR'}
    return (dict(current_nodes=nodes,critical_nodes={'safety':[nodes[0]]}), history,
            dict(current, **history), current,
            dict(current=nodes,historical_collected=['archive'],historical_collection_errors=[]))


def test_aggregation_cli_has_no_pytest_dependency():
    result = subprocess.run([sys.executable, '-S', '-m', 'tools.ci.sharding', '--help'],
                            cwd=sharding.ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize('attack', [None, 'extra_exclusion', 'missing_execution', 'linux', 'lost_test'])
def test_independent_review_uses_exact_windows_applicable_inventory(attack):
    from tools.ci.platform_contract import POSIX_NODES
    from tools.ci.validation_v2 import applicable_inventory
    excluded = sorted(POSIX_NODES)
    inventory = dict(current=['tests/a.py::test_ok', *excluded], platform_excluded=excluded.copy())
    execution = dict(status='PASS', actual_disjoint=True, count=1,
                     actual_union_equals_full_inventory=False,
                     actual_union_equals_applicable_inventory=True, platform_excluded=excluded.copy())
    receipt = dict(platform='Windows-2025Server', platform_excluded=excluded.copy())
    current = {'tests/a.py::test_ok': 'PASS'}
    if attack == 'extra_exclusion':
        inventory['platform_excluded'].append('tests/a.py::test_ok')
    elif attack == 'missing_execution':
        execution['platform_excluded'].pop()
    elif attack == 'linux':
        receipt['platform'] = 'Linux-6'
    elif attack == 'lost_test':
        current.clear()
    if attack:
        with pytest.raises(ValueError, match='platform'):
            applicable_inventory(inventory, execution, receipt, current)
    else:
        applicable = applicable_inventory(inventory, execution, receipt, current)
        assert applicable['current'] == ['tests/a.py::test_ok']
        assert len(inventory['current']) == 3


def test_complete_independent_comparison(evidence):
    assert comparison_pass(compare(*evidence))


@pytest.mark.parametrize('attack', ['lost_software','lost_safety','historical_pass','new_failure','outcome_drift','inventory_lie','lost_history'])
def test_coverage_regressions_are_refused(evidence, attack):
    baseline, history, full, current, inventory = copy.deepcopy(evidence)
    node = baseline['current_nodes'][0 if attack=='lost_safety' else 1]
    if attack in ('lost_software','lost_safety'):
        del current[node]
    elif attack == 'historical_pass':
        full['archive'] = 'PASS'
    elif attack == 'new_failure':
        current['new'] = full['new'] = 'FAIL'
        inventory['current'].append('new')
    elif attack == 'outcome_drift':
        full[node] = 'FAIL'
    elif attack == 'inventory_lie':
        inventory['current'].remove(node)
    else:
        inventory['historical_collected'] = []
    assert not comparison_pass(compare(baseline,history,full,current,inventory))


def test_duplicate_junit_node_is_refused(tmp_path):
    path=tmp_path/'duplicate.xml'
    path.write_text('<testsuite><testcase classname="same" name="node"/><testcase classname="same" name="node"/></testsuite>')
    with pytest.raises(ValueError,match='duplicate'):
        outcomes(path)


@pytest.mark.parametrize('suffix', [
    'test_function',
    'EvidenceTests::test_cash_price_is_not_extra_holder_income',
    'Outer::Inner::test_method[value.with.dots]',
    'Outer::test_method[value::with::separators]',
])
def test_junit_identity_matches_collection(tmp_path, suffix):
    node = 'tests/evidence/test_p3_d03.py::'+suffix
    qualified, bracket, parameter = suffix.partition('[')
    parts = qualified.split('::')
    root = ET.Element('testsuite')
    ET.SubElement(root, 'testcase',
                  classname='.'.join(['tests.evidence.test_p3_d03', *parts[:-1]]),
                  name=parts[-1] + bracket + parameter)
    path = tmp_path/'tests.xml'
    ET.ElementTree(root).write(path)
    assert outcomes(path, [node]) == {node: 'PASS'}


def test_ambiguous_junit_identity_is_refused(tmp_path):
    with pytest.raises(ValueError, match='ambiguous JUnit identity'):
        outcomes(tmp_path/'unused.xml', [
            'tests/example.py::Group::test_method',
            'tests/example/Group.py::test_method',
        ])


def test_uncollected_junit_node_is_not_hidden(tmp_path, evidence):
    path = tmp_path/'unexpected.xml'
    path.write_text('<testsuite><testcase classname="tests.unexpected" name="test_extra"/></testsuite>')
    baseline, history, full, current, inventory = evidence
    observed = outcomes(path, inventory['current'])
    full.update(observed)
    current.update(observed)
    result = compare(baseline, history, full, current, inventory)
    assert result['inventory_drift'] == ['tests/unexpected.py::test_extra']
    assert not comparison_pass(result)


def test_module_balance_is_deterministic_and_exhaustive():
    nodes = [f'tests/{module}.py::test_{i}' for module in 'abcd' for i in range(2)]
    weights = {f'tests/{m}.py': v for m, v in zip('abcd', [8, 5, 3, 2])}
    shards = sharding.partition(nodes, weights)
    assert shards == sharding.partition(nodes, dict(reversed(list(weights.items()))))
    assert sorted(n for shard in shards for n in shard) == sorted(nodes)
    for module in weights:
        assert sum(any(n.startswith(module + '::') for n in shard) for shard in shards) == 1
    assert [sum(weights[n.split('::')[0]] for n in shard) / 2 for shard in shards] == [8, 5, 5]


@pytest.mark.parametrize('nodes,weights', [([], {}), (['a', 'a'], {'a': 1}), (['new::test'], {})])
def test_undefined_partition_is_refused(nodes, weights):
    with pytest.raises(ValueError):
        sharding.partition(nodes, weights)


@pytest.mark.parametrize('measured', [False, True])
def test_new_modules_are_unmeasured_but_never_omitted(measured):
    modules = ['tests/research/test_alpha_robustness.py',
               'tests/research/test_factor_candidates.py',
               'tests/research/test_pipeline_feedback.py']
    nodes = [module + '::test_' + str(i) for module in modules for i in range(2)]
    weights = {'existing.py': 205.881} if measured else {}
    plan = sharding.module_plan(nodes, weights)
    assert all(p == dict(seconds=205.881 if measured else 60.0, status='UNMEASURED')
               for p in plan.values())
    shards = sharding.partition(nodes, weights)
    assert shards == sharding.partition(list(nodes), dict(weights))
    assert all(shards)
    assert sorted(n for shard in shards for n in shard) == sorted(nodes)
    assert all(not (set(shards[i]) & set(shards[j])) for i in range(3) for j in range(i))
    assert sharding.module_plan(['existing.py::test'], weights)['existing.py'] == (
        dict(seconds=205.881, status='MEASURED') if measured else
        dict(seconds=60.0, status='UNMEASURED'))


@pytest.mark.parametrize('modules', [1, 2])
def test_empty_shards_are_refused(modules):
    with pytest.raises(ValueError, match='empty shard'):
        sharding.partition([f'module{i}.py::test' for i in range(modules)], {})


@pytest.fixture(params=[3, 4])
def shard_count(request):
    return request.param


@pytest.fixture
def shard_receipts(tmp_path, monkeypatch, shard_count):
    nodes = [f'tests/{m}.py::test_node' for m in 'abcd'[:shard_count]]
    weights = {n.split('::')[0]: float(shard_count - i) for i, n in enumerate(nodes)}
    timings = tmp_path / 'timings.json'
    timings.write_text(json.dumps(timings_v1(weights)))
    monkeypatch.setattr(sharding, 'TIMINGS', timings)
    folders = []
    for i, node in enumerate(nodes):
        folder = tmp_path / str(i)
        folder.mkdir()
        folders.append(folder)
        inventory = dict(current=nodes, selected=[node], shard=i, shard_count=shard_count,
                         historical_collected=['old::test'], historical_collection_errors=['broken.py'],
                         module_plan=sharding.module_plan(nodes, weights))
        execution = dict(started=[node], completed=[node], exit_code=0, collection_errors=[])
        receipt = dict(status='PASS', exit_code=0, validation_inputs_unchanged=True,
                       shard=i, shard_count=shard_count,
                       counts=dict(tests=1, passed=1, failures=0, errors=0, skipped=0),
                       python='3.13.17', platform='Windows-2025Server', subject_sha='head',
                       github_pr_head_sha='head', validation_input_sha256={'source': 'bytes'},
                       dependencies_sha256='dependencies', environment={'TZ': 'UTC'}, elapsed_seconds=i+1)
        for name, value in [('selection', inventory), ('execution', execution), ('receipt', receipt)]:
            (folder / (name + '.json')).write_text(json.dumps(value))
        root = ET.Element('testsuite')
        ET.SubElement(root, 'testcase', classname='tests.' + 'abcd'[i], name='test_node')
        ET.ElementTree(root).write(folder / 'tests.xml')
        (folder / 'tests.log').write_text(node)
    return folders, tmp_path / 'combined'


@pytest.fixture
def pr_shard_receipts(shard_receipts, tmp_path):
    import hashlib
    import shutil
    folders, _ = shard_receipts
    root = tmp_path / 'pr'
    identity = dict(subject_sha='merge', github_pr_head_sha='pr-head', trusted_base_sha='base',
                    github_event_sha='event', github_run_id='123', github_run_attempt='2')
    for version in ('3.13', '3.14'):
        for shard, source in enumerate(folders):
            folder = root / version / str(shard) / 'current'
            shutil.copytree(source, folder)
            receipt = json.loads((folder / 'receipt.json').read_bytes())
            dependencies = 'pytest==8.0\nfactorlab==1.0\n'
            (folder / 'dependencies.txt').write_text(dependencies, encoding='utf-8')
            receipt.update(identity, suite='current', shard=shard, shard_count=len(folders), python=version + '.0',
                           dependencies_sha256=hashlib.sha256(dependencies.encode()).hexdigest())
            (folder / 'receipt.json').write_text(json.dumps(receipt))
    return root, tmp_path / 'verified-pr', identity


def test_pr_shards_verify_both_python_versions(pr_shard_receipts, shard_count):
    root, output, identity = pr_shard_receipts
    sharding.aggregate_pr(root, output, identity, shard_count)
    for version in ('3.13', '3.14'):
        receipt = json.loads((output / version / 'receipt.json').read_bytes())
        assert receipt['counts']['passed'] == shard_count
        assert all(receipt[key] == value for key, value in identity.items())


@pytest.mark.parametrize('attack', [
    'subject_sha', 'github_pr_head_sha', 'trusted_base_sha', 'github_event_sha',
    'github_run_id', 'github_run_attempt', 'missing', 'duplicate', 'failed', 'cancelled',
    'suite', 'receipt_shard', 'overlap', 'omission', 'dependencies', 'dependency_file',
    'environment', 'inputs', 'cross_python', 'all_stale', 'all_wrong_head', 'missing_identity',
])
def test_pr_shard_faults_fail_closed(pr_shard_receipts, attack, shard_count):
    root, output, identity = pr_shard_receipts
    folder = root / '3.14' / '1' / 'current'
    path = folder / 'receipt.json'
    receipt = json.loads(path.read_bytes())
    if attack in identity:
        receipt[attack] = 'wrong'
    elif attack in ('all_stale', 'all_wrong_head'):
        key = 'github_run_attempt' if attack == 'all_stale' else 'github_pr_head_sha'
        for candidate in root.glob('*/*/current/receipt.json'):
            data = json.loads(candidate.read_bytes())
            data[key] = 'old'
            candidate.write_text(json.dumps(data))
    elif attack == 'missing_identity':
        identity['trusted_base_sha'] = ''
    elif attack == 'missing':
        (folder / 'execution.json').unlink()
    elif attack in ('duplicate', 'overlap', 'omission'):
        name = 'selection.json' if attack == 'duplicate' else 'execution.json'
        target = folder / name
        data = json.loads(target.read_bytes())
        if attack == 'duplicate':
            data['shard'] = 0
        else:
            data['started'] = data['completed'] = ['tests/a.py::test_node'] if attack == 'overlap' else []
        target.write_text(json.dumps(data))
    elif attack in ('failed', 'cancelled'):
        receipt['exit_code'] = 1 if attack == 'failed' else 2
    elif attack == 'suite':
        receipt['suite'] = 'incremental'
    elif attack == 'receipt_shard':
        receipt['shard'] = 0
    elif attack == 'dependencies':
        receipt['dependencies_sha256'] = 'wrong'
    elif attack == 'dependency_file':
        (folder / 'dependencies.txt').write_text('other==1\n')
    elif attack == 'environment':
        receipt['environment']['TZ'] = 'other'
    elif attack == 'inputs':
        for candidate in (root / '3.14').glob('*/current/receipt.json'):
            data = json.loads(candidate.read_bytes())
            data['validation_input_sha256'] = {'other': 'bytes'}
            candidate.write_text(json.dumps(data))
    elif attack == 'cross_python':
        receipt['python'] = '3.13.0'
    if attack not in ('all_stale', 'all_wrong_head', 'inputs'):
        path.write_text(json.dumps(receipt))
    with pytest.raises((ValueError, FileNotFoundError)):
        sharding.aggregate_pr(root, output, identity, shard_count)
    assert not (output / '3.14' / 'receipt.json').exists()


def test_full_shard_cli_accepts_legacy_receipts(shard_receipts, monkeypatch, shard_count):
    folders, output = shard_receipts
    monkeypatch.setattr(sys, 'argv', ['sharding', '--shards', *map(str, folders),
                                     '--python', '3.13', '--output', str(output),
                                     *(['--shard-count', str(shard_count)] if shard_count == 4 else [])])
    sharding.main()
    receipt = json.loads((output / 'receipt.json').read_bytes())
    assert receipt['counts']['passed'] == shard_count
    assert 'trusted_base_sha' not in receipt
    assert 'github_run_id' not in receipt
    assert 'github_run_attempt' not in receipt


@pytest.mark.parametrize('missing', ['--subject-sha', '--pr-head-sha', '--trusted-base-sha',
                                     '--event-sha', '--run-id', '--run-attempt'])
def test_pr_shard_cli_requires_each_identity(pr_shard_receipts, monkeypatch, missing):
    root, output, identity = pr_shard_receipts
    flags = dict(zip(['--subject-sha', '--pr-head-sha', '--trusted-base-sha',
                      '--event-sha', '--run-id', '--run-attempt'], identity.values()))
    arguments = ['sharding', '--pr-shards', str(root), '--output', str(output)]
    for flag, value in flags.items():
        if flag != missing:
            arguments.extend([flag, value])
    monkeypatch.setattr(sys, 'argv', arguments)
    with pytest.raises(SystemExit) as exc:
        sharding.main()
    assert exc.value.code == 2
    assert not output.exists()


def test_actual_shards_aggregate_without_reexecuting_tests(shard_receipts, shard_count):
    folders, output = shard_receipts
    sharding.aggregate(folders, output, '3.13', shard_count)
    evidence = json.loads((output / 'execution.json').read_bytes())
    assert evidence['count'] == shard_count
    assert evidence['actual_disjoint'] and evidence['actual_union_equals_full_inventory']
    assert len(outcomes(output / 'tests.xml')) == shard_count


@pytest.mark.parametrize('attack', ['missing_shard', 'wrong_shard', 'missing_started', 'duplicate_completed',
    'overlap', 'failed', 'cancelled', 'collection_error', 'subject', 'inputs', 'changed_inputs',
    'dependencies', 'runtime', 'full_inventory', 'junit_missing', 'junit_failed', 'plan_only'])
def test_actual_shard_faults_fail_closed(shard_receipts, attack, shard_count):
    folders, output = shard_receipts
    if attack == 'missing_shard':
        folders.pop()
    elif attack.startswith('junit_'):
        root = ET.Element('testsuite')
        if attack == 'junit_failed':
            ET.SubElement(ET.SubElement(root, 'testcase', classname='tests.b', name='test_node'), 'failure')
        ET.ElementTree(root).write(folders[1] / 'tests.xml')
    else:
        target = 'selection' if attack in ('wrong_shard', 'full_inventory') else (
            'execution' if attack in ('missing_started', 'duplicate_completed', 'overlap',
                                      'cancelled', 'collection_error', 'plan_only') else 'receipt')
        path = folders[1] / (target + '.json')
        data = json.loads(path.read_bytes())
        if attack == 'wrong_shard': data['shard'] = 0
        elif attack == 'missing_started': data['started'] = []
        elif attack == 'duplicate_completed': data['completed'] *= 2
        elif attack == 'overlap': data['started'] = data['completed'] = ['tests/a.py::test_node']
        elif attack == 'failed': data['exit_code'] = 1
        elif attack == 'cancelled': data['exit_code'] = 2
        elif attack == 'collection_error': data['collection_errors'] = ['broken.py']
        elif attack == 'subject': data['subject_sha'] = 'other'
        elif attack == 'inputs': data['validation_input_sha256'] = {}
        elif attack == 'changed_inputs': data['validation_inputs_unchanged'] = False
        elif attack == 'dependencies': data['dependencies_sha256'] = 'other'
        elif attack == 'runtime': data['python'] = '3.14.0'
        elif attack == 'full_inventory': data['current'].append('unexpected.py::test_node')
        elif attack == 'plan_only': data['started'] = data['completed'] = []
        path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        sharding.aggregate(folders, output, '3.13', shard_count)
    assert not output.exists()


@pytest.mark.parametrize('fail', [False, True])
def test_execution_inventory_records_real_pytest_reports(tmp_path, fail):
    test = tmp_path / 'test_serial.py'
    test.write_text('def test_real():\n    assert ' + str(not fail) + '\n')
    evidence = tmp_path / 'execution.json'
    (tmp_path / 'pytest.ini').write_text('[pytest]\n')
    code = '''import sys, pytest
from pathlib import Path
from tools.ci.current_validation import ExecutionInventory
class Config:
    def getoption(self, name): return Path(sys.argv[2])
raise SystemExit(pytest.main([sys.argv[1], '-q', '-o', 'addopts=', '-c', str(Path(sys.argv[1]).parent / 'pytest.ini')], plugins=[ExecutionInventory(Config())]))
'''
    result = subprocess.run([sys.executable, '-c', code, str(test), str(evidence)],
                            cwd=sharding.ROOT, capture_output=True, text=True)
    assert result.returncode == int(fail), result.stdout + result.stderr
    actual = json.loads(evidence.read_bytes())
    assert len(actual['started']) == len(actual['completed']) == 1
    assert actual['started'] == actual['completed']
    assert actual['exit_code'] == int(fail)


@pytest.mark.parametrize('count', [3, 4])
def test_collection_partitions_full_inventory_before_sharding(tmp_path, monkeypatch, count):
    from tools.ci.targeted_validation import POSIX_NODES
    nodes = [f'tests/{module}.py::test_{i}' for i, module in enumerate('abcd'[:count])]
    nodes += sorted(POSIX_NODES)
    monkeypatch.setattr(validation_layers, 'historical_nodes', lambda: {'old.py::test_old', 'broken.py'})
    weights = tmp_path / 'weights.json'
    weights.write_text(json.dumps(timings_v1({n.split('::')[0]: i+1 for i, n in enumerate(nodes)})))
    monkeypatch.setattr(sharding, 'TIMINGS', weights)
    inventory = tmp_path / 'selection.json'
    deselected = []
    options = {'--historical-only': False, '--current-shard': 1, '--current-shard-count': count,
               '--current-layer-inventory': inventory}
    config = SimpleNamespace(getoption=options.__getitem__, hook=SimpleNamespace(
        pytest_deselected=lambda items: deselected.extend(item.nodeid for item in items)))
    items = [SimpleNamespace(nodeid=n) for n in [*nodes, 'old.py::test_old']]
    current_validation.pytest_collection_modifyitems(config, items)
    observed = json.loads(inventory.read_bytes())
    assert observed['current'] == nodes
    assert observed['selected'] == [item.nodeid for item in items]
    assert set(observed['selected']) | set(deselected) == {*nodes, 'old.py::test_old'}
    assert observed['historical_collection_errors'] == ['broken.py']
