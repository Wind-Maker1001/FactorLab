from copy import deepcopy
from types import SimpleNamespace

import pytest

from factorlab.strategies.runtime_migration import require_compatible, require_drained, _PROBE


@pytest.mark.parametrize('mutation', ['none', 'source', 'extra', 'dependency', 'closure', 'imported', 'binding', 'package'])
@pytest.mark.parametrize('stage', ['consumer', 'warmup'])
def test_funding_carry_transition_rejects_unproved_changes(mutation, stage):
    from tools.migrate_p16_04_runtime import PACKAGES, SOURCE_PAIRS, WARMUP_SOURCE_PAIRS, qualify
    pairs = SOURCE_PAIRS if stage == 'consumer' else WARMUP_SOURCE_PAIRS
    introduced = next(name for name, pair in pairs.items() if pair[0] is None)
    manifest = dict(package_id=next(iter(PACKAGES.values())))
    previous = dict(manifest=manifest, binding=dict(runtime_sha256='old', package_id=manifest['package_id']),
        sources={name: pair[0] for name, pair in pairs.items() if pair[0] is not None},
        dependencies={'existing': 'original'}, interpreter={'python': 'same'})
    replacement = deepcopy(previous)
    replacement['binding']['runtime_sha256'] = 'new'
    replacement['sources'].update({name: pair[1] for name, pair in pairs.items()})
    old_closure = new_closure = {'factorlab.strategies.loader'}
    if mutation == 'source':
        replacement['sources'][next(iter(pairs))] = 'unreviewed'
    elif mutation == 'extra':
        replacement['sources']['factorlab.trading.execution'] = 'unreviewed'
    elif mutation == 'dependency':
        replacement['dependencies']['existing'] = 'changed'
    elif mutation == 'closure':
        new_closure = old_closure | {'factorlab.factors.market'}
    elif mutation == 'imported':
        old_closure = new_closure = old_closure | {introduced}
    elif mutation == 'binding':
        replacement['binding']['package_id'] = 'other'
    elif mutation == 'package':
        manifest['package_id'] = 'other'
    if mutation == 'none':
        qualify(previous, replacement, manifest, old_closure, new_closure, stage=stage)
    else:
        with pytest.raises(ValueError):
            qualify(previous, replacement, manifest, old_closure, new_closure, stage=stage)


@pytest.mark.parametrize('mutation', ['none', 'source', 'closure', 'package', 'dependency'])
@pytest.mark.parametrize('stage', ['boundary', 'scheduling', 'turnover', 'async', 'nullable'])
def test_four_instance_history_boundary_requires_exact_transition(mutation, stage):
    from tools.migrate_p16_04_runtime import (
        BOUNDARY_PACKAGES, BOUNDARY_SOURCE_PAIRS, SCHEDULING_SOURCE_PAIRS,
        TURNOVER_SOURCE_PAIRS, ASYNC_PACKAGES, ASYNC_SOURCE_PAIRS, NULLABLE_SOURCE_PAIRS, qualify)

    pairs = {'boundary': BOUNDARY_SOURCE_PAIRS, 'scheduling': SCHEDULING_SOURCE_PAIRS,
             'turnover': TURNOVER_SOURCE_PAIRS, 'async': ASYNC_SOURCE_PAIRS,
             'nullable': NULLABLE_SOURCE_PAIRS}[stage]
    packages = ASYNC_PACKAGES if stage in {'async', 'nullable'} else BOUNDARY_PACKAGES
    manifest = dict(package_id=packages['p16-04-funding-carry'])
    previous = dict(manifest=manifest, binding=dict(runtime_sha256='old', package_id=manifest['package_id']),
        sources={name: pair[0] for name, pair in pairs.items() if pair[0] is not None},
        dependencies={'existing': 'original'}, interpreter={'python': 'same'})
    replacement = deepcopy(previous)
    replacement['binding']['runtime_sha256'] = 'new'
    replacement['sources'] = {name: pair[1] for name, pair in pairs.items()}
    old_closure = new_closure = {'factorlab.strategies.funding_carry_runtime'}
    if mutation == 'source':
        replacement['sources'][next(iter(pairs))] = 'unreviewed'
    elif mutation == 'closure':
        new_closure = old_closure | {'factorlab.integrations.binance_futures_trading.demo_instance_host'}
    elif mutation == 'package':
        manifest['package_id'] = 'other'
    elif mutation == 'dependency':
        replacement['dependencies']['existing'] = 'changed'
    if mutation == 'none':
        qualify(previous, replacement, manifest, old_closure, new_closure, stage=stage)
    else:
        with pytest.raises(ValueError):
            qualify(previous, replacement, manifest, old_closure, new_closure, stage=stage)


@pytest.mark.parametrize('mutation', ['baseline', 'candidate', 'source', 'dependency', 'runtime'])
def test_combined_turnover_recovery_binds_exact_qualified_transition(mutation):
    from tools.migrate_p16_04_runtime import (
        BOUNDARY_PACKAGES, TURNOVER_SOURCE_PAIRS, turnover_recovery_verifier)

    manifest = dict(package_id=BOUNDARY_PACKAGES['p16-04-funding-carry'])
    previous = dict(manifest=manifest,
        binding=dict(runtime_sha256='old', package_id=manifest['package_id']),
        sources={name: pair[0] for name, pair in TURNOVER_SOURCE_PAIRS.items() if pair[0] is not None},
        dependencies={'existing': 'original'}, interpreter={'python': 'same'})
    replacement = deepcopy(previous)
    replacement['binding']['runtime_sha256'] = 'new'
    replacement['sources'] = {name: pair[1] for name, pair in TURNOVER_SOURCE_PAIRS.items()}
    candidate = dict(replacement['binding'], package_id='repaired-package')
    closure = {'factorlab.strategies.funding_carry_runtime'}
    if mutation in {'source', 'dependency', 'runtime'}:
        if mutation == 'source':
            replacement['sources'][next(iter(TURNOVER_SOURCE_PAIRS))] = 'unreviewed'
        elif mutation == 'dependency':
            replacement['dependencies']['existing'] = 'changed'
        else:
            candidate['runtime_sha256'] = 'unqualified'
        with pytest.raises(ValueError):
            turnover_recovery_verifier(previous, replacement, manifest, closure, closure, candidate)
        return
    verify = turnover_recovery_verifier(previous, replacement, manifest, closure, closure, candidate)
    baseline = deepcopy(previous['binding'])
    verify(baseline, candidate)
    registered = dict(baseline, runtime_sha256='initial-registered-runtime')
    admitted_verify = turnover_recovery_verifier(previous, replacement, manifest, closure, closure,
        candidate, registered_binding=registered)
    admitted_verify(registered, candidate)
    with pytest.raises(ValueError, match='binding changed'):
        admitted_verify(baseline, candidate)
    with pytest.raises(ValueError, match='registered package binding'):
        turnover_recovery_verifier(previous, replacement, manifest, closure, closure,
            candidate, registered_binding=dict(registered, package_id='other'))
    if mutation == 'baseline':
        baseline['runtime_sha256'] = 'other-original'
    else:
        candidate['runtime_sha256'] = 'other-candidate'
    with pytest.raises(ValueError, match='binding changed'):
        verify(baseline, candidate)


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


@pytest.mark.parametrize('dependency', ['absent', 'present', 'unreviewed'])
def test_frozen_boundary_probe_records_absence_without_ignoring_other_imports(tmp_path, dependency):
    import ast
    from importlib.util import resolve_name
    from tools.migrate_p16_04_runtime import BOUNDARY_PACKAGES, boundary_probe_script

    module = 'factorlab.research.cross_sectional_data'
    source = tmp_path / 'cross_sectional_data.py'
    source.write_text('def offline():\n    from .data_versions import read_partition\n')
    modules = {module: source}
    parent = tmp_path / '__init__.py'
    parent.write_text('')
    modules['factorlab.research'] = parent
    if dependency == 'present':
        path = tmp_path / 'data_versions.py'
        path.write_text('def read_partition():\n    return 1\n')
        modules['factorlab.research.data_versions'] = path
    elif dependency == 'unreviewed':
        source.write_text('def offline():\n    from .unknown_dependency import operation\n')
    tree = ast.parse(boundary_probe_script(BOUNDARY_PACKAGES['p16-04-funding-carry']))
    visit = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'visit')
    namespace = dict(ast=ast, resolve_name=resolve_name, modules=modules, sources={},
        visited=set(), framework=set(), ast_identity=ast_identity)
    exec(compile(ast.Module(body=[visit], type_ignores=[]), '<boundary import proof>', 'exec'), namespace)
    if dependency == 'unreviewed':
        with pytest.raises(ValueError, match='unresolved runtime import'):
            namespace['visit'](module)
    else:
        namespace['visit'](module)
        if dependency == 'absent':
            assert namespace['sources']['factorlab.research.data_versions.read_partition'] == (
                'absent:frozen-offline-research-dependency')
        else:
            assert 'factorlab.research.data_versions' in namespace['sources']
            assert 'factorlab.research.data_versions.read_partition' not in namespace['sources']


def test_probe_simulation_context_is_explicit(monkeypatch):
    from factorlab.strategies.runtime_migration import probe
    calls = []
    def output(args, **kwargs):
        calls.append(args)
        return '{}'
    monkeypatch.setattr('factorlab.strategies.runtime_migration.subprocess.check_output', output)
    assert probe('python', 'package') == {}
    assert probe('python', 'package', demo_validation=True) == {}
    assert calls[0][-1] == 'default'
    assert calls[1][-1] == 'demo'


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


def test_migration_registry_retains_installed_predecessor_and_rejects_future_edits():
    import ast
    import subprocess
    from factorlab.strategies.runtime_migration import _AUDITED
    tree = ast.parse(subprocess.check_output(['git', 'show',
        'd912c8e:src/factorlab/strategies/runtime_migration.py']))
    tree.body = [node for node in tree.body if not (isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == '_AUDITED' for target in node.targets))]
    allowed = _AUDITED['factorlab.strategies.runtime_migration']
    assert ast_identity(tree) in allowed
    tree.body.append(ast.Expr(value=ast.Constant(value='unaudited future change')))
    assert ast_identity(tree) not in allowed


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


def test_compute_closure_can_be_proved_for_installed_framework():
    import ast
    from hashlib import sha256
    from importlib.util import resolve_name
    from pathlib import Path
    from factorlab.strategies.loader import SOURCE_ROOT
    modules = {}
    for path in (SOURCE_ROOT / 'factorlab').rglob('*.py'):
        parts = list(path.relative_to(SOURCE_ROOT).with_suffix('').parts)
        if parts[-1] == '__init__':
            parts.pop()
        modules['.'.join(parts)] = path
    tree = ast.parse(_PROBE)
    visit = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'visit')
    namespace = dict(ast=ast, sha256=sha256, resolve_name=resolve_name, ast_identity=ast_identity,
        visited=set(), sources={}, modules=modules,
        framework={'factorlab.strategies.loader', 'factorlab.strategies.worker', 'factorlab.strategies.package'})
    exec(compile(ast.Module(body=[visit], type_ignores=[]), '<probe traversal>', 'exec'), namespace)
    for name in ('factorlab.strategies.loader', 'factorlab.strategies.worker',
                 'factorlab.strategies.decision_runtime', 'factorlab.strategies.v69_runtime'):
        namespace['visit'](name)
    assert 'factorlab.integrations.alpaca.cloud_runtime' not in namespace['sources']
    assert 'factorlab.integrations.binance_futures_trading.demo_cloud_storage' not in namespace['sources']
    assert 'factorlab._filesystem' in namespace['sources']
    assert 'factorlab.integrations.binance_futures_trading.demo_cloud_monitor' not in namespace['sources']


def test_idle_receive_admission_preserves_full_recovery_and_rejects_readiness_changes():
    import ast
    import subprocess
    from factorlab.strategies.runtime_migration import _AUDITED

    relative = 'src/factorlab/integrations/alpaca/cloud_runtime.py'
    before = subprocess.check_output(['git', 'show', '40143a9:' + relative]).decode()
    after = subprocess.check_output([
        'git', 'show', '38b9f24e00a5ac8ff5721c8676d7afa8fc034ccb:' + relative]).decode()
    expected = before.replace('socket.recv(timeout=min(timeout, supervisor.interval))',
                              'socket.recv(timeout=min(timeout, supervisor.interval, 1))')
    expected = expected.replace(
        "                            db.execute('INSERT INTO events(received_at,channel,symbol,payload) VALUES (?,?,?,?)',\n"
        "                                       (event.received_at.isoformat(), event.channel, event.symbol,\n"
        "                                        json.dumps(event.payload)))",
        "                            if event.channel != 'quotes':\n"
        "                                db.execute('INSERT INTO events(received_at,channel,symbol,payload) VALUES (?,?,?,?)',\n"
        "                                           (event.received_at.isoformat(), event.channel, event.symbol,\n"
        "                                            json.dumps(event.payload)))")
    assert ast.dump(ast.parse(after)) == ast.dump(ast.parse(expected))
    allowed = _AUDITED['factorlab.integrations.alpaca.cloud_runtime']
    assert ast_identity(ast.parse(before)) in allowed
    assert ast_identity(ast.parse(after)) in allowed
    unsafe = after.replace("value['healthy'] = (value['account_recovered'] and value['error'] is None",
                           "value['healthy'] = (True and value['error'] is None")
    assert ast_identity(ast.parse(unsafe)) not in allowed
    assert ast_identity(ast.parse(after.replace('supervisor.interval, 1)', 'supervisor.interval, 2)'))) not in allowed


def test_audited_host_changes_admit_only_outside_strategy_import_closure(tmp_path):
    import ast
    from hashlib import sha256
    name = 'factorlab.integrations.alpaca.cloud_runtime'
    path = tmp_path / 'cloud_runtime.py'
    import json
    segment = _PROBE.split('audited = ', 1)[1].split('# Freeze interpreter,', 1)[0]
    segment = 'audited = ' + segment
    before = 'def owner_lock(): return 1\nclass MarketWorker:\n def run(self): return 1\n'
    after = 'def owner_lock(): return 1\nclass MarketWorker:\n def run(self): return 2\nclass StreamRetention: pass\n'
    allowed = [ast_identity(ast.parse(text))
               for text in (before, after)]

    def digest(text, imported=False):
        path.write_text(text)
        tree = ast.parse(text)
        full = ast_identity(tree)
        namespace = dict(ast=ast, sha256=sha256, modules={name: path}, json=json, ast_identity=ast_identity,
            sys=SimpleNamespace(argv=['probe', 'package', json.dumps({name: allowed})]),
            visited={name} if imported else set(), sources={name: full} if imported else {})
        exec(compile(segment, '<audited host proof>', 'exec'), namespace)
        return namespace['sources'][name]

    before = 'def owner_lock(): return 1\nclass MarketWorker:\n def run(self): return 1\n'
    after = 'def owner_lock(): return 1\nclass MarketWorker:\n def run(self): return 2\nclass StreamRetention: pass\n'
    assert digest(before) == digest(after)
    assert digest(before, True) != digest(after, True)
    with pytest.raises(ValueError, match='unsupported audited runtime contents'):
        digest(after.replace('owner_lock(): return 1', 'owner_lock(): return 2'))
    with pytest.raises(ValueError, match='unsupported audited runtime contents'):
        digest(after.replace('run(self): return 2', 'run(self): return 3'))


@pytest.mark.parametrize('name', [
    'factorlab.integrations.binance_futures_trading.demo_cloud_storage',
    'factorlab.integrations.disaster_recovery'])
def test_incremental_recovery_admission_preserves_imported_compute_closure(name, tmp_path):
    import ast
    import json
    import subprocess
    from factorlab.strategies.runtime_migration import _AUDITED
    path = tmp_path / 'recovery.py'
    revision = {
        'factorlab.integrations.binance_futures_trading.demo_cloud_storage':
            '31dd310fc9079412ef39f669d40063e89299cf97',
        'factorlab.integrations.disaster_recovery':
            '20472893ad236c88bce02388889b0f9f94c73cf6',
    }[name]
    path.write_bytes(subprocess.check_output([
        'git', 'show', revision + ':src/' + name.replace('.', '/') + '.py']))
    old = subprocess.check_output(['git', 'show',
        '44cb49bf499298a27075cebe17b1e667d8aaaba9:src/' + name.replace('.', '/') + '.py'])
    segment = 'audited = ' + _PROBE.split('audited = ', 1)[1].split('# Freeze interpreter,', 1)[0]

    def sources(imported):
        namespace = dict(ast=ast, json=json, ast_identity=ast_identity, modules={name: path},
            sys=SimpleNamespace(argv=['probe', 'package', json.dumps({name: _AUDITED[name]})]),
            visited={name} if imported else set(),
            sources={name: ast_identity(ast.parse(path.read_bytes()))} if imported else {})
        exec(compile(segment, '<recovery host proof>', 'exec'), namespace)
        return namespace['sources']

    current = sources(False)
    old_digest = ast_identity(ast.parse(old))
    assert old_digest in _AUDITED[name]
    assert sources(True)[name] != old_digest
    before = evidence()
    after = deepcopy(before)
    before['sources'] = {name: old_digest}
    after['sources'] = sources(True)
    with pytest.raises(ValueError, match='sources'):
        require_compatible(before, after, before['manifest'])
    assert current[name].startswith('audited:')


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


@pytest.mark.parametrize('variant', ['external', 'binance-frozen', 'v69', 'v179', 'v182'])
def test_actual_baseline_candidate_probe_preserves_package_and_rejects_economic_upgrade(
        tmp_path, paired_release_interpreters, stability_release_interpreters, monkeypatch, variant):
    import json
    from dataclasses import asdict
    from pathlib import Path
    from factorlab.strategies.package import build_package, install_package
    from factorlab.strategies.loader import SOURCE_ROOT
    root = SOURCE_ROOT.parent
    workspace, interpreters = paired_release_interpreters
    archive = tmp_path / 'package.zip'
    if variant == 'binance-frozen':
        from examples.external_strategy.run import example_manifest
        manifest = build_package(root / 'examples',
            example_manifest('c', commit='a' * 40, account_id='demo'), archive)
    elif variant == 'v69':
        from factorlab.integrations.alpaca.native_v69 import NATIVE_V69_WRAPPER
        from factorlab.strategies.v69_runtime import V69AlpacaStrategy
        source = tmp_path / 'native'
        source.mkdir()
        (source / 'strategy.py').write_bytes(NATIVE_V69_WRAPPER)
        spec = V69AlpacaStrategy(account_id='paper').describe()
        fields = asdict(spec)
        requirements = {key: fields[key] for key in ('data', 'schedule', 'state', 'capital', 'execution')}
        requirements['capital']['requested'] = '0'
        manifest = build_package(source, dict(schema_version=2, interface='FACTORLAB_DECISION_V2',
            strategy_id=spec.strategy_id, strategy_version=spec.version, market=spec.market,
            account_id='paper', symbols=spec.symbols, execution_mode='quantity_deltas',
            requirements=requirements, code_commit='a' * 40, entrypoint='strategy:Strategy',
            files={'strategy.py': ''}, configuration={'account_id': 'paper'}, dependencies=[],
            evidence={'native_strategy': 'V69_CAUSAL', 'journal': 'portfolio.sqlite3'},
            migration='wait_flat'), archive)
    elif variant == 'external':
        from examples.alpaca_balanced.strategy import BalancedPortfolio
        configuration = dict(account_id='paper', symbols=['SPY', 'IWM'], capital='100')
        spec = BalancedPortfolio(**configuration).describe()
        fields = asdict(spec)
        requirements = {key: fields[key] for key in ('data', 'schedule', 'state', 'capital', 'execution')}
        requirements['capital']['requested'] = '100'
        manifest = build_package(root / 'examples/alpaca_balanced', dict(schema_version=2,
            interface='FACTORLAB_DECISION_V2', strategy_id=spec.strategy_id, strategy_version=spec.version,
            market=spec.market, account_id='paper', symbols=spec.symbols, execution_mode='target_weights',
            requirements=requirements, code_commit='a' * 40, entrypoint='strategy:BalancedPortfolio',
            files={'strategy.py': ''}, configuration=configuration, dependencies=[],
            evidence={'offline': True}, migration='wait_flat'), archive)
    else:
        from factorlab.strategies.v179_v182_runtime import build_blend_strategy_package
        artifact = json.loads((root / 'examples/v179_v182_alpaca/artifacts/v179_v182_ridge_target.json').read_text())
        manifest = build_blend_strategy_package(variant=variant, account_id='paper', capital='100',
            model_artifact=artifact, code_commit='a' * 40, destination=archive, evidence={'offline': True})
    release, _ = install_package(archive, tmp_path / 'releases')
    from test_p10_12_policy_admission import migration
    probes = [migration.policy_probe(python, release) for python in interpreters]
    previous, production, announcements, reliability, policy, capital_policy, replacement = [result for result, _ in probes]
    if variant != 'binance-frozen':
        from tools import migrate_p11_01_runtime as stability
        baseline_python, qualified_python = stability_release_interpreters
        baseline, baseline_closure = stability.probe(baseline_python, release)
        qualified, qualified_closure = stability.probe(qualified_python, release)
        transition = json.loads(stability.RUNTIME_STABILITY_TRANSITION_FILE.read_text())
        # Fixture packages retain their generated identities throughout both probes.
        monkeypatch.setattr(stability, 'REVIEW_FIX_PACKAGES', {variant: manifest['package_id']})
        receipt = stability.qualify(baseline, qualified, manifest, baseline_closure,
                                    qualified_closure, transition, runtime_stability=True)
        assert receipt['kind'] == 'P11_04_RUNTIME_STABILITY_TRANSITION'
        with pytest.raises(ValueError, match='sources'):
            require_compatible(baseline, qualified, manifest)
        current_closure = probes[-1][1]
        if variant in ('v69', 'v179', 'v182'):
            shared_math = 'factorlab.strategies.target_math'
            assert shared_math in current_closure - qualified_closure
            assert shared_math not in qualified['sources']
            assert replacement['sources'][shared_math]
        assert 'factorlab.strategies.confirmation_replay' in current_closure - qualified_closure
        assert current_closure - baseline_closure - {'factorlab._filesystem'}
        with pytest.raises(ValueError, match='^unsupported compute closure transition$'):
            stability.qualify(baseline, replacement, manifest, baseline_closure,
                              current_closure, transition, runtime_stability=True)
        # Isolate source qualification from the earlier closure rejection: the
        # historical compute allowance must not authorize new financial semantics.
        with pytest.raises(ValueError, match=r'^unsupported exact source pair: factorlab\.'):
            stability.qualify(baseline, replacement, manifest, baseline_closure,
                              qualified_closure, transition, runtime_stability=True)
        with pytest.raises(ValueError, match='sources'):
            require_compatible(baseline, replacement, manifest)
    for baseline in (previous, production):
        assert baseline['binding']['runtime_sha256'] != replacement['binding']['runtime_sha256']
        with pytest.raises(ValueError, match='sources'):
            require_compatible(baseline, replacement, manifest)
    require_compatible(announcements, reliability, manifest)
    require_compatible(reliability, announcements, manifest)
    for baseline in (announcements, reliability):
        with pytest.raises(ValueError, match='sources'):
            require_compatible(baseline, replacement, manifest)
    if variant == 'v69':
        receipt = migration.require_policy_transition(
            reliability, policy, manifest, probes[3][1], probes[4][1])
        assert receipt['kind'] == 'HOST_POLICY_CHANGE'
        current_receipt = migration.require_policy_transition(
            reliability, capital_policy, manifest, probes[3][1], probes[5][1])
        assert current_receipt['kind'] == 'HOST_POLICY_CHANGE'
        assert current_receipt['source_pairs'] != receipt['source_pairs']
        with pytest.raises(ValueError):
            migration.require_policy_transition(
                reliability, replacement, manifest, probes[3][1], probes[6][1])
        for label, target in (('historical', policy), ('capital-policy', capital_policy)):
            directory = tmp_path / label
            directory.mkdir()
            _assert_admitted_runtime_chain(directory, manifest, production['binding'],
                reliability['binding'], target['binding'])
    # Economic changes use a new qualified package, never a same-package receipt.
    import subprocess
    revision = subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip()
    upgraded_manifest = build_package(release, dict(manifest, code_commit=revision),
                                     tmp_path / 'upgraded.zip')
    upgraded_release, _ = install_package(tmp_path / 'upgraded.zip', tmp_path / 'releases')
    upgraded, _ = migration.policy_probe(interpreters[-1], upgraded_release)
    assert upgraded['manifest'] == upgraded_manifest
    assert upgraded['binding']['package_id'] != announcements['binding']['package_id']
    with pytest.raises(ValueError, match='installed package|identity'):
        require_compatible(announcements, upgraded, manifest)
    if variant != 'binance-frozen':
        _assert_new_package_binding(tmp_path, manifest, upgraded_manifest,
                                   announcements['binding'], replacement['binding'], upgraded['binding'])
    if variant == 'v69':
        _assert_admitted_runtime_chain(tmp_path, manifest, previous['binding'],
            production['binding'], announcements['binding'])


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
        visited=set(), sources={}, modules={}, framework=set())
    exec(compile(ast.Module(body=[visit], type_ignores=[]), '<probe traversal>', 'exec'), namespace)
    with tempfile.TemporaryDirectory() as directory:
        namespace.update(package=Path(directory), entry_file='strategy.py', entry_parent='',
                         package_mode=False, synthetic='factorlab_selected_strategy')
        path = Path(directory) / 'strategy.py'
        path.write_text("__import__('factorlab.integrations.alpaca.cloud_runtime')")
        with pytest.raises(ValueError, match='dynamic code'):
            namespace['visit']('strategy', path, True)
