from copy import deepcopy
from types import SimpleNamespace

import pytest

from factorlab.strategies.runtime_migration import require_compatible, require_drained, _PROBE








@pytest.mark.parametrize('mutation', ['none', 'active', 'switch', 'reason', 'orders', 'nondeterministic'])
def test_original_xrp_worker_retry_requires_exact_execution_free_replay(mutation):
    from tools.recover_p16_04_worker import PACKAGE, qualify
    snapshot = dict(active=PACKAGE, stable=PACKAGE, previous='fallback')
    switch = dict(old=PACKAGE, new='fallback', phase='ROLLBACK', selection=None,
                  policy='wait_flat', boot='', reason='WAIT_OLD_POSITIONS')
    requested = dict(old=PACKAGE, new='fallback', failed_new=PACKAGE,
                     reason='STRATEGY_FAILED:StrategyWorkerError')
    first = dict(targets={}, orders=[], cancellations=[], state={'sequence': 1})
    second = deepcopy(first)
    if mutation == 'active':
        snapshot['active'] = 'other'
    elif mutation == 'switch':
        switch['new'] = 'other'
    elif mutation == 'reason':
        requested['reason'] = 'UNRELATED_FAILURE'
    elif mutation == 'orders':
        first['orders'] = second['orders'] = ['BUY']
    elif mutation == 'nondeterministic':
        second['state']['sequence'] = 2
    if mutation == 'none':
        qualify(snapshot, switch, requested, first, second)
    else:
        with pytest.raises(ValueError):
            qualify(snapshot, switch, requested, first, second)




def test_probe_simulation_context_is_explicit(monkeypatch):
    from factorlab.strategies.runtime_migration import probe
    calls = []
    def output(args, **kwargs):
        calls.append(args)
        return '{}'
    monkeypatch.setattr('factorlab.strategies.runtime_migration.subprocess.check_output', output)
    assert probe('python', 'package') == {}
    assert probe('python', 'package', demo_validation=True) == {}
    assert calls[0][-2] == 'default'
    assert calls[1][-2] == 'demo'


def test_batch_inventory_is_shared_without_sharing_package_collections(monkeypatch, tmp_path):
    import ast
    import json
    import sys
    from pathlib import Path
    from factorlab.strategies import runtime_migration

    captured = []
    def output(args, **kwargs):
        captured.append(args)
        return '{"immutable": false}'
    monkeypatch.setattr(runtime_migration.subprocess, 'check_output', output)
    runtime_migration.probe_batch('python', [('first', False), ('second', True)])
    script = captured[0][4]
    assert script.count(runtime_migration._MODULE_INVENTORY) == 1
    tree = ast.parse(script)
    assignment = next(node for node in tree.body if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == 'package_probe' for target in node.targets))
    package_probe = ast.literal_eval(assignment.value)
    assert runtime_migration._MODULE_INVENTORY not in package_probe
    assert 'sources = {}' in package_probe
    assert 'visited = set()' in package_probe
    assert 'contract_imports = set()' in package_probe
    loop = next(node for node in tree.body if isinstance(node, ast.For)
        and isinstance(node.target, ast.Tuple) and [item.id for item in node.target.elts] == ['package', 'demo'])
    (tmp_path / 'factorlab').mkdir()
    (tmp_path / 'factorlab' / 'compute.py').write_text('')
    scans = []
    original = Path.rglob
    def inventory(path, pattern):
        scans.append(path)
        return original(path, pattern)
    monkeypatch.setattr(Path, 'rglob', inventory)
    namespace = dict(Path=Path, SOURCE_ROOT=tmp_path, sys=SimpleNamespace(executable=sys.executable),
        requests=json.loads(captured[0][5]), state_database='', results=[], package_timings=[], references=[],
        package_probe="strategy = SimpleNamespace(binding={'runtime_sha256': 'runtime'}, package_manifest={}, close=lambda: None)\nsources = {}\ncompute_sources = {}\ncontract = {}\ncontract_imports = set()\nvisited = set()\nloaded_seconds = closure_seconds = 0",
        SimpleNamespace=SimpleNamespace)
    exec(runtime_migration._MODULE_INVENTORY, namespace)
    exec(compile(ast.Module(body=[loop], type_ignores=[]), '<batch packages>', 'exec'), namespace)
    assert scans == [tmp_path / 'factorlab']
    assert len(namespace['results']) == 2
    assert namespace['results'][0]['sources'] is not namespace['results'][1]['sources']


def ast_identity(tree):
    import ast
    import json
    from hashlib import sha256
    node = next(node for node in ast.parse(_PROBE).body
        if isinstance(node, ast.FunctionDef) and node.name == 'ast_identity')
    namespace = dict(ast=ast, json=json, sha256=sha256)
    exec(compile(ast.Module(body=[node], type_ignores=[]), '<canonical AST>', 'exec'), namespace)
    return namespace['ast_identity'](tree)


def test_ast_identity_ignores_empty_version_fields_but_preserves_semantics():
    import ast
    original = ast.parse('def compute(x): return x + 1')
    changed = ast.parse('def compute(x): return x + 1')
    function = changed.body[0]
    function._fields = (*function._fields, 'new_optional_field')
    function.new_optional_field = None
    assert ast_identity(original) == ast_identity(changed)
    function.new_optional_field = [ast.Constant(value='semantic')]
    assert ast_identity(original) != ast_identity(changed)
    assert ast_identity(original) != ast_identity(ast.parse('def compute(x): return x + 2'))


def test_generated_entrypoints_verify_interpreter_and_preserve_body(tmp_path):
    import ast
    from hashlib import file_digest, sha256
    import os
    import sys
    import venv
    from pathlib import Path
    tree = ast.parse(_PROBE)
    functions = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                 and node.name in {'file_identity', 'dependency_identity'}]
    identities = []
    body = b'import sys\nfrom pip._internal.cli.main import main\nsys.exit(main())\n'
    for label in ('old', 'replacement'):
        environment = tmp_path / label
        venv.EnvBuilder(with_pip=False).create(environment)
        scripts = environment / ('Scripts' if sys.platform == 'win32' else 'bin')
        python = scripts / ('python.exe' if sys.platform == 'win32' else 'python')
        alias = scripts / 'verified-python3'
        os.link(python, alias)
        entry = scripts / 'pip'
        def write(interpreter, payload):
            entry.write_bytes(b'#!' + os.fsencode(interpreter) + b'\n' + payload)
        namespace = dict(Path=Path, sha256=sha256, file_digest=file_digest, os=os,
            sys=SimpleNamespace(executable=str(python)),
            sysconfig=SimpleNamespace(get_path=lambda key: str(scripts)))
        exec(compile(ast.Module(body=functions, type_ignores=[]), '<entrypoint identity>', 'exec'), namespace)
        write(python, body)
        identities.append(namespace['dependency_identity'](entry))
        current = tmp_path / (label + '-current')
        if sys.platform == 'win32':
            import subprocess
            subprocess.run(['cmd', '/c', 'mklink', '/J', str(current), str(environment)],
                check=True, capture_output=True)
        else:
            current.symlink_to(environment, target_is_directory=True)
        namespace['sys'].executable = str(current / scripts.name / python.name)
        assert namespace['dependency_identity'](entry) == identities[-1]
        write(alias, body)
        assert namespace['dependency_identity'](entry) == identities[-1]
        write(python, body + b'print("changed")\n')
        assert namespace['dependency_identity'](entry) != identities[-1]
        wrong = scripts.parent / 'other/bin/python'
        wrong.parent.mkdir(parents=True)
        os.link(python, wrong)
        write(wrong, body)
        with pytest.raises(ValueError, match='interpreter'):
            namespace['dependency_identity'](entry)
    assert identities[0] == identities[1]


def evidence():
    return dict(manifest={'package_id': 'package'}, binding=dict(package_id='package',
        runtime_sha256='old', configuration={'size': '1'}, model={'sha256': 'frozen'}),
        sources={'strategy': 'compute'}, dependencies={'numpy': 'wheel-bytes'},
        interpreter={'stdlib': 'stdlib-bytes'})


def test_same_compute_allows_new_runtime_identity():
    old = evidence()
    new = deepcopy(old)
    new['binding']['runtime_sha256'] = 'new-host'
    require_compatible(old, new, old['manifest'])


@pytest.mark.parametrize('field', ['sources', 'dependencies', 'interpreter', 'manifest'])
def test_changed_compute_or_environment_is_not_admitted(field):
    old = evidence()
    new = deepcopy(old)
    new[field] = {'changed': True}
    with pytest.raises(ValueError):
        require_compatible(old, new, old['manifest'])


@pytest.mark.parametrize('field', ['configuration', 'model', 'package_id'])
def test_identity_check_is_never_bypassed(field):
    old = evidence()
    new = deepcopy(old)
    new['binding'][field] = 'changed'
    with pytest.raises(ValueError, match='identity'):
        require_compatible(old, new, old['manifest'])


def test_uncommitted_frozen_events_must_drain_but_committed_receipts_survive():
    binding = {'instance_id': 'one'}
    committed = {'binding': binding, 'event_id': 'committed'}
    frozen = {'binding': binding, 'event_id': 'frozen'}
    store = SimpleNamespace(binding=lambda: binding,
        decision=lambda package, event, identity: {'saved': True} if event == 'committed' else None)
    require_drained(store, 'package', [committed, {'binding': {'instance_id': 'other'}}])
    with pytest.raises(ValueError, match='drain frozen event frozen'):
        require_drained(store, 'package', [committed, frozen])


def test_binance_frozen_inputs_come_from_controller_journal(tmp_path):
    import sqlite3
    from factorlab.strategies.runtime_migration import _events
    from factorlab.trading.storage import dumps
    from factorlab.integrations.binance_futures_trading.demo_runtime import journal_id
    binding = {'instance_id': 'one', 'account_id': 'original-demo-account'}
    event = {'binding': binding, 'event_id': 'frozen'}
    path = tmp_path / journal_id(binding['account_id']) / 'controller.sqlite3'
    path.parent.mkdir()
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE demo_instance_inputs(instance_id,package_id,event_id,payload)')
        for owner, package in (('one', 'active'), ('other', 'active'), ('one', 'old')):
            db.execute('INSERT INTO demo_instance_inputs VALUES(?,?,?,?)',
                (owner, package, 'frozen', dumps(event)))
    # An unrelated portfolio DB must not hide the controller's frozen input.
    sqlite3.connect(tmp_path / 'portfolio.sqlite3').close()
    store = SimpleNamespace(instance_id='one', binding=lambda: binding,
        decision=lambda *args: None)
    events = list(_events(tmp_path, 'binance', store, 'active'))
    assert events == [event]
    with pytest.raises(ValueError, match='drain frozen event frozen'):
        require_drained(store, 'active', events)
    store.decision = lambda *args: {'committed': True}
    require_drained(store, 'active', events)


@pytest.mark.parametrize('active', [False, True])
def test_demo_installer_migration_failure_restores_original_active_state(active):
    import ast
    from pathlib import Path
    from factorlab.strategies.loader import SOURCE_ROOT
    tree = ast.parse((SOURCE_ROOT.parent / 'tools/install_demo_strategy_runtime.py').read_text())
    main = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'main')
    lock = next(node for node in main.body if isinstance(node, ast.With))
    start = next(i for i, node in enumerate(lock.body) if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == 'was_active' for target in node.targets))
    code = ast.Module(body=lock.body[start:start + 3], type_ignores=[])
    calls = []
    def command(*args):
        calls.append(args)
        if args[:2] == ('systemctl', 'show'):
            return 'active' if active else 'inactive'
        if args[0] == 'runuser':
            raise ValueError('incompatible')
    namespace = dict(command=command, UNIT='execute.service', python='new',
        STATE=Path('/state'), old_venv=Path('/old'), preparation='/state/runtime-admissions/prepared.json')
    with pytest.raises(ValueError, match='incompatible'):
        exec(compile(code, '<installer>', 'exec'), namespace)
    assert (('systemctl', 'start', 'execute.service') in calls) is active


@pytest.mark.parametrize('active', [False, True])
@pytest.mark.parametrize('migration', ['default', 'p11-review-fixes'])
@pytest.mark.parametrize('failure', ['prepare', 'admit'])
def test_alpaca_installer_migration_failure_restores_original_active_state(tmp_path, active, migration, failure):
    import shutil
    import subprocess
    from factorlab.strategies.loader import SOURCE_ROOT
    shell = shutil.which('sh')
    if shell is None:
        pytest.skip('POSIX installer requires sh')
    text = (SOURCE_ROOT.parent / 'tools/install_alpaca_paper_runtime.sh').read_text()
    fragment = text.split('    was_active=false', 1)[1].split('\nfi\nln -s', 1)[0]
    import shlex
    import sys
    fragment = fragment.replace('"$base/current/venv/bin/python"', shlex.quote(sys.executable))
    script = ('set -eu\nsystemctl() { '
        'if [ "$1" = show ]; then '
        'case "$3" in --property=MainPID) printf "0\\n"; return;; '
        '--property=ExecStart) printf "%s\\n" "{ path=/old/python ; argv[]=/old/python -m runtime ; }"; return;; esac; '
        'printf "%s\\n" '
        + shlex.quote('FACTORLAB_ALPACA_STATE_ROOT=/state/r01-return PYTHONPATH=' + SOURCE_ROOT.as_posix())
        + '; return; fi; '
        'printf "%s\\n" "$*"; '
        'if [ "$1" = is-active ]; then return ' + ('0' if active else '3') + '; fi; }\n'
        'runuser() { printf "%s\\n" "$*" >&2; '
        + ('case "$*" in *--prepare*) printf \'%s\\n\' \'{"preparation":"/state/proof.json"}\'; return 0;; esac; '
           if failure == 'admit' else '')
        + 'return 1; }\nrelease=/new\nbase=/old\nmigration=' + migration + '\nwas_active=false' + fragment)
    result = subprocess.run([shell, '-c', script], text=True, capture_output=True)
    assert result.returncode == 1
    stopped = migration == 'p11-review-fixes' or failure == 'admit'
    assert ('start factorlab-alpaca-paper.service' in result.stdout) is (active and stopped)
    assert ('stop factorlab-alpaca-paper.service' in result.stdout) is stopped
    assert '--state-root /state/r01-return' in result.stderr
    assert ('--review-fixes' in result.stderr) is (migration == 'p11-review-fixes')




@pytest.fixture
def dependency_probe(tmp_path):
    import ast
    import json
    from hashlib import sha256
    from importlib.util import resolve_name
    from factorlab.strategies.runtime_migration import _PACKAGE_PROBE

    root = tmp_path / 'factorlab'
    root.mkdir()
    (root / '__init__.py').write_text('')
    (root / 'compute.py').write_text('def compute(): return 1\n')
    (root / 'other_market.py').write_text('def execute(): return 1\n')
    package = tmp_path / 'package'
    package.mkdir()
    entry = package / 'strategy.py'
    entry.write_text('from factorlab.compute import compute\n')
    segment = 'sources = {}\n' + _PACKAGE_PROBE.split('sources = {}\n', 1)[1].split(
        'compute_files = ', 1)[0]

    def collect(symbols=()):
        modules = {'factorlab': root / '__init__.py',
                   'factorlab.compute': root / 'compute.py',
                   'factorlab.other_market': root / 'other_market.py'}
        namespace = dict(ast=ast, json=json, sha256=sha256, resolve_name=resolve_name,
            modules=modules, package=package, compute_mode=True,
            contract_symbols=set(symbols), contract_imports=set(),
            strategy=SimpleNamespace(package_manifest={'entrypoint': 'strategy:Strategy'}))
        exec(compile(segment, '<dependency closure>', 'exec'), namespace)
        namespace['visit']('factorlab_selected_strategy.strategy', entry, True)
        return dict(evidence(), sources=namespace['sources'],
                    compute_closure=sorted(namespace['visited']))

    return root, entry, collect


def test_deferred_missing_edge_retains_absence_provenance(dependency_probe):
    root, _, collect = dependency_probe
    (root / 'compute.py').write_text('def compute():\n    from factorlab.absent import value\n    return value\n')
    old = collect()
    assert old['sources']['deferred:factorlab.compute:factorlab.absent.value'] == 'absent'


def test_measured_export_does_not_exempt_independent_parent_import(dependency_probe):
    root, entry, collect = dependency_probe
    entry.write_text('from factorlab.compute import compute\n')
    symbols = ['factorlab.compute.compute']
    before = collect(symbols)
    (root / '__init__.py').write_text('unrelated_export = 2\n')
    assert collect(symbols)['sources'] == before['sources']
    entry.write_text('from factorlab.compute import compute\nimport factorlab\n')
    before = collect(symbols)
    (root / '__init__.py').write_text('unrelated_export = 3\n')
    with pytest.raises(ValueError, match='sources'):
        require_compatible(before, collect(symbols), before['manifest'])


def test_class_method_missing_dependency_retains_absence(dependency_probe):
    root, _, collect = dependency_probe
    (root / 'compute.py').write_text('class Preparation:\n'
        '    def read(self):\n'
        '        from .absent import read_partition\n'
        '        return read_partition()\n')
    result = collect()
    assert result['sources']['deferred:factorlab.compute:factorlab.absent.read_partition'] == 'absent'


def test_unexecuted_offline_reference_does_not_require_method_dependency(dependency_probe):
    root, _, collect = dependency_probe
    (root / 'compute.py').write_text('class Preparation:\n'
        '    def read(self):\n'
        '        from .absent import partition_reader\n'
        '        return partition_reader()\n'
        'def load_offline(preparation):\n'
        '    return preparation.read()\n'
        'def compute(): return 1\n')
    result = collect()
    assert result['sources']['deferred:factorlab.compute:factorlab.absent.partition_reader'] == 'absent'
    with (root / 'compute.py').open('a') as source:
        source.write('load_offline(Preparation())\n')
    with pytest.raises(ValueError, match='unresolved runtime import'):
        collect()


def test_class_method_called_during_initialization_is_not_deferred(dependency_probe):
    root, _, collect = dependency_probe
    (root / 'compute.py').write_text('class Preparation:\n'
        '    def read(self):\n'
        '        from .absent import read_partition\n'
        'Preparation().read()\n')
    with pytest.raises(ValueError, match='unresolved runtime import'):
        collect()


def test_top_level_missing_dependency_still_rejected(dependency_probe):
    root, _, collect = dependency_probe
    (root / 'compute.py').write_text('from factorlab.absent import value\n')
    with pytest.raises(ValueError, match='unresolved runtime import'):
        collect()


def test_unused_lazy_parent_export_is_not_executed(dependency_probe):
    root, _, collect = dependency_probe
    (root / '__init__.py').write_text('def __getattr__(name):\n'
        '    from factorlab.unavailable import research\n    return research\n')
    assert 'factorlab.compute' in collect()['sources']


def test_requested_lazy_parent_export_is_traversed(dependency_probe):
    root, entry, collect = dependency_probe
    (root / '__init__.py').write_text('def __getattr__(name):\n'
        '    from factorlab.unavailable import research\n    return research\n')
    entry.write_text('from factorlab import research\n')
    with pytest.raises(ValueError, match='unresolved runtime import'):
        collect()


def test_parent_top_level_helper_dynamic_import_is_rejected(dependency_probe):
    root, _, collect = dependency_probe
    (root / '__init__.py').write_text('def initialize():\n'
        '    return __import__("dynamic")\ninitialize()\n')
    with pytest.raises(ValueError, match='dynamic code loading'):
        collect()


def test_unrelated_market_change_does_not_change_compatibility(dependency_probe):
    root, _, collect = dependency_probe
    old = collect()
    (root / 'other_market.py').write_text('def execute(): return 2\n')
    new = collect()
    assert 'factorlab.other_market' not in new['sources']
    require_compatible(old, new, old['manifest'])


@pytest.mark.parametrize('dependency', ['compute.py', '__init__.py'])
def test_imported_dependency_and_parent_change_are_refused(dependency_probe, dependency):
    root, _, collect = dependency_probe
    old = collect()
    (root / dependency).write_text('def compute(): return 2\n')
    with pytest.raises(ValueError, match='sources'):
        require_compatible(old, collect(), old['manifest'])


def test_old_only_dependency_cannot_disappear(dependency_probe):
    root, entry, collect = dependency_probe
    old = collect()
    entry.write_text('def compute(): return 1\n')
    (root / 'compute.py').unlink()
    new = collect()
    assert 'factorlab.compute' in old['compute_closure']
    assert 'factorlab.compute' not in new['compute_closure']
    with pytest.raises(ValueError, match='sources'):
        require_compatible(old, new, old['manifest'])


@pytest.mark.parametrize('boundary', ['funding', 'allocation'])
def test_public_compute_contract_rejects_invalid_implementation(monkeypatch, boundary):
    from factorlab.strategies.runtime_contract import measure_compute_contract
    if boundary == 'funding':
        monkeypatch.setattr('factorlab.factors.market.funding_sum', lambda cumulative, hours: cumulative)
    else:
        monkeypatch.setattr('factorlab.portfolio.construction.construct_targets',
                            lambda scores, *args, **kwargs: scores * 2)
    with pytest.raises((AssertionError, ValueError)):
        measure_compute_contract()


@pytest.fixture(scope='module')
def executor_contract():
    from factorlab.strategies.runtime_contract import measure_contract
    return measure_contract([])


@pytest.mark.parametrize('mutation', ['required', 'field', 'enum', 'worker', 'roundtrips'])
def test_executor_contract_rejects_incompatible_boundary(executor_contract, mutation):
    from factorlab.strategies.runtime_contract import require_contract
    old = deepcopy(executor_contract)
    new = deepcopy(old)
    name = next(iter(new['schemas']))
    if mutation == 'required':
        new['schemas'][name]['required_new'] = dict(type='str', required=True)
    elif mutation == 'field':
        new['schemas'][name].pop(next(iter(new['schemas'][name])))
    elif mutation == 'enum':
        enum = next(iter(new['enums'].values()))
        enum.pop(next(iter(enum)))
    elif mutation == 'worker':
        new['worker']['migrated']['sequence'] = 99
    else:
        new['roundtrips'][0] = 'changed'
    with pytest.raises(ValueError, match='incompatible executor'):
        require_contract(old, new)


def test_executor_contract_allows_additive_optional_schema(executor_contract):
    from factorlab.strategies.runtime_contract import require_contract
    new = deepcopy(executor_contract)
    next(iter(new['schemas'].values()))['optional_new'] = dict(type='bool', required=False, default=False)
    require_contract(executor_contract, new)


def test_retained_frozen_input_requires_exact_compute_state_and_identity(executor_contract):
    from factorlab.strategies.identity import content_identity
    binding = {'instance_id': 'one'}
    event = dict(binding=binding, event_id='frozen', state={'sequence': 8})
    old = evidence()
    old.update(contract=deepcopy(executor_contract), compute_sources=old['sources'], contract_imports=[])
    old['contract']['state'] = dict(checkpoints=[], ledgers=[], frozen_inputs=[content_identity(event)])
    new = deepcopy(old)
    new['binding']['runtime_sha256'] = 'new'
    new['sources'] = {'executor': 'changed'}
    store = SimpleNamespace(binding=lambda: binding, decision=lambda *args: None,
        _runtime_binding=lambda package: 'original',
        _require_runtime_binding=lambda *args: None)
    require_drained(store, 'package', [event], runtime_pair=(old, new))
    with pytest.raises(ValueError, match='drain frozen'):
        require_drained(store, 'package', [event])
    changed = deepcopy(event)
    changed['state']['sequence'] = 9
    with pytest.raises(ValueError, match='frozen input changed'):
        require_drained(store, 'package', [changed], runtime_pair=(old, new))
    new['compute_sources'] = {'strategy': 'changed'}
    with pytest.raises(ValueError, match='compute_sources'):
        require_drained(store, 'package', [event], runtime_pair=(old, new))


def test_state_measurement_uses_private_copies_and_preserves_restart(tmp_path):
    from contextlib import closing
    import sqlite3
    from factorlab.strategies.deployment import DeploymentStore
    from factorlab.strategies.runtime_contract import measure_state
    from factorlab.trading.portfolio_execution import PortfolioStore
    from factorlab.trading.storage import PaperStore

    database = tmp_path / 'strategy-deployment.sqlite3'
    with closing(DeploymentStore(database)):
        pass
    with closing(PortfolioStore(tmp_path / 'portfolio.sqlite3')) as capital:
        capital.db.execute("INSERT INTO events VALUES('ownership', 'immutable-owner')")
        capital.db.commit()
    journal = tmp_path / 'journal'
    journal.mkdir()
    with closing(PaperStore(journal / 'controller.sqlite3')) as controller:
        controller.db.execute("INSERT INTO events VALUES('unknown-order', 'original-unknown')")
        controller.db.commit()
    first = measure_state(database)
    assert first == measure_state(database)
    assert {row['path'] for row in first['ledgers']} == {
        'portfolio.sqlite3', 'journal/controller.sqlite3'}
    with closing(sqlite3.connect(journal / 'controller.sqlite3')) as controller:
        assert controller.execute("SELECT payload FROM events WHERE id='unknown-order'").fetchone() == ('original-unknown',)
    with closing(sqlite3.connect(tmp_path / 'portfolio.sqlite3')) as capital:
        assert capital.execute("SELECT payload FROM events WHERE id='ownership'").fetchone() == ('immutable-owner',)


def test_alpaca_filenames_distinguish_committed_historical_versions(tmp_path):
    from contextlib import closing
    from hashlib import sha256
    from factorlab.strategies.deployment import DeploymentStore
    from factorlab.strategies.runtime_contract import measure_state
    from factorlab.trading.storage import dumps

    database = tmp_path / 'strategy-deployment.sqlite3'
    binding = {'instance_id': 'historical', 'account_id': 'synthetic'}
    event = {'binding': binding, 'event_id': 'same-watermark', 'panel': 'x' * 10000}
    events = tmp_path / 'events'
    events.mkdir()
    for version in ('previous', 'current'):
        key = sha256(dumps([[[key, binding[key]] for key in sorted(binding)],
                            version, event['event_id']]).encode()).hexdigest()
        (events / (key + '.json')).write_text(dumps(event))
    with closing(DeploymentStore(database)) as store:
        store.db.execute('INSERT INTO instance_decisions VALUES(?,?,?,?,?)',
                         ('historical', 'previous', event['event_id'], 'identity', '{}'))
        store.db.commit()
    assert len(measure_state(database)['payloads']) == 1
    with closing(DeploymentStore(database)) as store:
        store.db.execute('INSERT INTO instance_decisions VALUES(?,?,?,?,?)',
                         ('historical', 'current', event['event_id'], 'identity', '{}'))
        store.db.commit()
    assert measure_state(database)['payloads'] == []
    (events / ('0' * 64 + '.json')).write_text(dumps(event))
    assert len(measure_state(database)['payloads']) == 1


def test_large_historical_inputs_stream_without_retained_payloads(tmp_path):
    from contextlib import closing
    from factorlab.strategies.deployment import DeploymentStore
    from factorlab.strategies.runtime_contract import measure_state, require_contract
    from factorlab.trading.storage import PaperStore, dumps

    database = tmp_path / 'strategy-deployment.sqlite3'
    with closing(DeploymentStore(database)) as store:
        store.db.executemany('INSERT INTO instance_decisions VALUES(?,?,?,?,?)',
            [('historical', 'package', str(i), 'identity', '{}') for i in range(100)])
        store.db.commit()
    journal = tmp_path / 'journal'
    journal.mkdir()
    path = journal / 'controller.sqlite3'
    with closing(PaperStore(path)) as store:
        store.db.execute('CREATE TABLE demo_instance_inputs(instance_id,package_id,event_id,payload)')
        store.db.executemany('INSERT INTO demo_instance_inputs VALUES(?,?,?,?)',
            [('historical', 'package', str(i), dumps({'event_id': str(i), 'panel': 'x' * 100000}))
             for i in range(100)])
        store.db.commit()
    original = measure_state(database)
    assert original['payloads'] == []
    assert original['frozen_inputs'] == []
    before = dict(schemas={}, enums={}, roundtrips=[], worker={}, state=original)
    with closing(PaperStore(path)) as store:
        store.db.execute("UPDATE demo_instance_inputs SET payload=? WHERE event_id='50'",
                         (dumps({'event_id': '50', 'panel': 'changed'}),))
        store.db.commit()
    changed = measure_state(database)
    assert changed['payloads'] == []
    with pytest.raises(ValueError, match='ledger contents'):
        require_contract(before, dict(before, state=changed))


@pytest.fixture(scope='module')
def paired_release_interpreters(tmp_path_factory):
    import io
    import os
    from pathlib import Path
    import shutil
    import subprocess
    import sys
    import tarfile
    import venv
    from importlib.metadata import distribution
    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name
    from factorlab.strategies.loader import SOURCE_ROOT

    root = SOURCE_ROOT.parent
    workspace = tmp_path_factory.mktemp('runtime-pair')
    baselines = []
    for revision in ('47e58d9044e27dc47fc140f87b48b73531db6d3f',
                     '80d22fa23b2bedd557684dd4db9559e6180ffb9e',
                     '2e02729157b1e6a9c277506533d1af1fc1a6a1a0',
                     'e9791e129fb9e0de8a489d17691e959023849e21',
                     'e451adc3308ae401e8e5bb8cc8dc3f6a930b6d14',
                     '88ad2efc00fbf9367466875904f59407c0ff5270'):
        baseline = workspace / revision
        baseline.mkdir()
        archive = subprocess.check_output(['git', '-C', str(root), 'archive', revision, 'src'])
        with tarfile.open(fileobj=io.BytesIO(archive)) as source:
            source.extractall(baseline, filter='data')
        baselines.append(baseline / 'src')
    dependencies = workspace / 'dependencies'
    dependencies.mkdir()
    pending = ['numpy', 'pandas', 'tzdata', 'pyarrow']
    copied = set()
    while pending:
        name = canonicalize_name(pending.pop())
        if name in copied:
            continue
        copied.add(name)
        dist = distribution(name)
        for requirement in dist.requires or ():
            dependency = Requirement(requirement)
            if dependency.marker is None or dependency.marker.evaluate({'extra': ''}):
                pending.append(dependency.name)
        for file in dist.files:
            relative = Path(file)
            if '..' in relative.parts or relative.suffix == '.pyc':
                continue
            source = Path(dist.locate_file(file))
            if not source.is_file():
                continue
            target = dependencies / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.link(source, target)
            except OSError:
                shutil.copyfile(source, target)
    reviewed_capital = workspace / 'reviewed-capital'
    shutil.copytree(baselines[4], reviewed_capital)
    (reviewed_capital / 'factorlab/trading/capital.py').write_bytes(subprocess.check_output(
        ['git', 'show', 'dcff4f4:src/factorlab/trading/capital.py'], cwd=root))
    interpreters = []
    for label, sources in (('previous', baselines[0]), ('production', baselines[1]),
                           ('announcements', baselines[2]), ('reliability', baselines[3]),
                           ('policy', baselines[4]), ('capital-policy', reviewed_capital),
                           ('replacement', baselines[5])):
        env = workspace / label
        venv.EnvBuilder(with_pip=False).create(env)
        python = env / ('Scripts/python.exe' if sys.platform == 'win32' else 'bin/python')
        site = Path(subprocess.check_output([str(python), '-I', '-c',
            'import sysconfig; print(sysconfig.get_path("purelib"))'], text=True).strip())
        shutil.copytree(dependencies, site, dirs_exist_ok=True, copy_function=os.link)
        (site / 'runtime-pair.pth').write_text(str(sources) + '\n')
        interpreters.append(python)
    return workspace, interpreters


@pytest.fixture(scope='module')
def stability_release_interpreters(paired_release_interpreters):
    import io
    import json
    import os
    import shutil
    from pathlib import Path
    import subprocess
    import sys
    import tarfile
    import venv
    from factorlab.strategies.loader import SOURCE_ROOT

    workspace, _ = paired_release_interpreters
    transition = json.loads((SOURCE_ROOT.parent / 'tools/migration/p11_04_transition.json').read_text())
    interpreters = []
    # Final qualified P11-04 submission (#284), before subsequent mainline refactors.
    for label, revision in (
            ('baseline', transition['qualification']['previous_revision']),
            ('qualified', 'da3820233d9cd9fb90f4aacdaee2a9babd2a29b7')):
        release = workspace / ('stability-' + label)
        release.mkdir()
        archive = subprocess.check_output(['git', 'archive', revision, 'src'], cwd=SOURCE_ROOT.parent)
        with tarfile.open(fileobj=io.BytesIO(archive)) as source:
            source.extractall(release, filter='data')
        environment = workspace / ('stability-interpreter-' + label)
        venv.EnvBuilder(with_pip=False).create(environment)
        python = environment / ('Scripts/python.exe' if sys.platform == 'win32' else 'bin/python')
        site = Path(subprocess.check_output([str(python), '-I', '-c',
            'import sysconfig; print(sysconfig.get_path("purelib"))'], text=True).strip())
        shutil.copytree(workspace / 'dependencies', site, dirs_exist_ok=True, copy_function=os.link)
        (site / 'runtime-pair.pth').write_text(str(release / 'src') + '\n')
        interpreters.append(python)
    return interpreters




def _assert_new_package_binding(tmp_path, original_manifest, upgraded_manifest,
                                original, rejected, upgraded):
    from contextlib import closing
    from factorlab.strategies.deployment import DeploymentStore
    owner = dict(market=original_manifest['market'], account_id=original_manifest['account_id'],
                 strategy_id=original_manifest['strategy_id'], instance_id='migration',
                 allocation_id='original-allocation')
    with closing(DeploymentStore(tmp_path / 'package-bindings.db')) as registry:
        registry.register_instance(owner)
        with closing(registry.for_instance('migration')) as view:
            view.register_package(original_manifest)
            view.bind_runtime(original_manifest['package_id'], original)
            with pytest.raises(ValueError, match='runtime identity changed'):
                view.bind_runtime(original_manifest['package_id'], rejected)
            view.register_package(upgraded_manifest)
            view.bind_runtime(upgraded_manifest['package_id'], upgraded)
            view.bind_runtime(original_manifest['package_id'], original)
            assert view.db.execute('SELECT count(*) FROM instance_runtime_admissions').fetchone()[0] == 0


def _assert_admitted_runtime_chain(tmp_path, manifest, original, admitted, replacement):
    from contextlib import closing
    from factorlab.strategies.deployment import DeploymentStore
    package = manifest['package_id']
    binding = dict(market=manifest['market'], account_id='paper', strategy_id='V69_CAUSAL',
        instance_id='V69_CAUSAL', allocation_id='v69-original')
    with closing(DeploymentStore(tmp_path / 'deployments.sqlite3')) as registry:
        registry.register_instance(binding)
        with closing(registry.for_instance('V69_CAUSAL')) as view:
            view.adopt_existing(manifest, {'weekly': 'unchanged'}, 'saved-event',
                {'journal_id': 'portfolio.sqlite3', 'source_code_sha256': original['code_sha256']},
                verify=lambda *args: None)
            view.bind_runtime(package, original)
            # This records the already-authorized production admission, rather
            # than claiming its economic changes qualify for today's proof.
            assert view.admit_runtime_upgrade(package, original, admitted)
            saved = view._runtime_binding(package)['binding']
            before = view.snapshot()
            assert view.admit_runtime_upgrade(package, admitted, replacement)
            assert not view.admit_runtime_upgrade(package, admitted, replacement)
            view.bind_runtime(package, replacement)
            view.bind_runtime(package, admitted)
            view.bind_runtime(package, original)
            assert view._runtime_binding(package)['binding'] == saved
            assert view.snapshot() == before
            chain = view._rows('runtime_admissions', 'package_id=? AND runtime_sha256=?',
                (package, replacement['runtime_sha256'])).fetchone()
            assert chain['previous_runtime_sha256'] == admitted['runtime_sha256']


def test_probe_rejects_dynamic_code_loading_before_admission():
    # Exercise the exact probe traversal without starting or importing a strategy.
    import ast
    from hashlib import sha256
    from importlib.util import resolve_name
    from pathlib import Path
    import tempfile
    tree = ast.parse(_PROBE)
    visit = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'visit')
    namespace = dict(ast=ast, sha256=sha256, resolve_name=resolve_name, ast_identity=ast_identity,
        visited=set(), parent_only=set(), sources={}, modules={}, framework=set())
    exec(compile(ast.Module(body=[visit], type_ignores=[]), '<probe traversal>', 'exec'), namespace)
    with tempfile.TemporaryDirectory() as directory:
        namespace.update(package=Path(directory), entry_file='strategy.py', entry_parent='',
                         package_mode=False, synthetic='factorlab_selected_strategy')
        path = Path(directory) / 'strategy.py'
        path.write_text("__import__('factorlab.integrations.alpaca.cloud_runtime')")
        with pytest.raises(ValueError, match='dynamic code'):
            namespace['visit']('strategy', path, True)
