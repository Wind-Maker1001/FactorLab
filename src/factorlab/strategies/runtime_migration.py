"""Fail-closed same-package executor admission under the market owner lock."""
import argparse
from contextlib import closing, contextmanager
from copy import copy
from hashlib import sha256
import inspect
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from uuid import uuid4

from . import runtime_evidence, runtime_contract

from .deployment import DeploymentStore
from .identity import content_identity
from .package_closure import package_compute_files
from .package import read_package
from .loader import SOURCE_ROOT
from factorlab.trading.storage import decode, dumps


# Execute this identical probe with both interpreters; the old release need not
# contain this module. No credentials, live data, or strategy decisions are used.
_PACKAGE_PROBE = r'''
import ast
from hashlib import sha256, file_digest
from importlib.metadata import distributions
from importlib.util import resolve_name
import json
from pathlib import Path
import platform
import os
import sys
import sysconfig
from time import perf_counter
from factorlab.strategies.loader import LoadedStrategy, SOURCE_ROOT
from factorlab.trading.storage import dumps

root = SOURCE_ROOT / 'factorlab'
package = Path(sys.argv[1])
options = {'demo_validation': True} if sys.argv[3] == 'demo' else {}
started = perf_counter()
strategy = LoadedStrategy.from_strategy_package(package, trusted=True, **options)
loaded_seconds = perf_counter() - started
started = perf_counter()
modules = {}
for path in root.rglob('*.py'):
    relative = path.relative_to(SOURCE_ROOT).with_suffix('')
    parts = list(relative.parts)
    if parts[-1] == '__init__':
        parts.pop()
    modules['.'.join(parts)] = path
state_database = sys.argv[4] if len(sys.argv) > 4 else ''
state_contract = measure_state(state_database) if state_database else None
contract = measure_contract([] if state_contract is None else state_contract['payloads'])
contract['state'] = None if state_contract is None else {
    key: value for key, value in state_contract.items() if key != 'payloads'}
contract_symbols = set(contract['symbols'])
contract_imports = set()
compute_mode = True
sources = {}
visited = set()
framework = {'factorlab.strategies.loader', 'factorlab.strategies.worker',
             'factorlab.strategies.package'}

def ast_identity(tree):
    # ast.dump presentation and optional fields change between Python releases.
    # Encode populated semantic fields ourselves; locations and empty optional
    # fields carry no executable meaning. New populated fields remain identity.
    def canonical(value):
        if isinstance(value, ast.AST):
            return [type(value).__name__, [[name, canonical(item)]
                for name, item in sorted(ast.iter_fields(value))
                if item is not None and item != []]]
        if isinstance(value, list):
            return [canonical(item) for item in value]
        return [type(value).__name__, repr(value)]
    return sha256(json.dumps(canonical(tree), separators=(',', ':'), ensure_ascii=True).encode()).hexdigest()


entry_file = strategy.package_manifest['entrypoint'].split(':')[0].replace('.', '/') + '.py'
entry_parent = entry_file.rpartition('/')[0]
package_mode = bool(strategy.package_manifest.get('package', False))
synthetic = 'factorlab_selected_strategy'


parent_only = set()
boundary_provenance = {}

def visit(name, path=None, external=False, initializer=False):
    if name in visited and (initializer or name not in parent_only):
        return
    visited.add(name)
    if initializer:
        parent_only.add(name)
    else:
        parent_only.discard(name)
    path = path or modules[name]
    tree = ast.parse(path.read_bytes(), filename=str(path))
    sources[name] = ast_identity(tree)
    base = name if path.name == '__init__.py' else name.rpartition('.')[0]
    if external and path.is_relative_to(package):
        relative = path.relative_to(package).as_posix()
        if relative == entry_file:
            base = synthetic if package_mode else ''
        elif package_mode:
            prefix = entry_parent + '/' if entry_parent else ''
            if relative.startswith(prefix):
                parts = relative[len(prefix):-3].split('/')
                base = '.'.join([synthetic] + parts[:-1])
    traversal = tree
    if initializer and path.name == '__init__.py':
        # Existing submodule imports do not invoke lazy module exports. Keep
        # decorators/defaults and all ordinary helpers in the executed closure.
        traversal = ast.Module(body=[node for node in tree.body if not (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name in {'__getattr__', '__dir__'}
            and not node.decorator_list and not node.args.defaults
            and not any(default is not None for default in node.args.kw_defaults)
            and not any(isinstance(reference, ast.Name) and reference.id == node.name
                for statement in tree.body if statement is not node
                for reference in ast.walk(statement)))], type_ignores=[])
    deferred = set()
    for definition in ast.walk(traversal):
        if isinstance(definition, (ast.FunctionDef, ast.AsyncFunctionDef)):
            own_nodes = {id(item) for statement in definition.body for item in ast.walk(statement)}
            referenced = any((isinstance(item, ast.Name) and item.id == definition.name
                              or isinstance(item, ast.Attribute) and item.attr == definition.name)
                for item in ast.walk(traversal) if id(item) not in own_nodes)
            if not referenced and definition.name not in {'__getattr__', '__dir__'}:
                for statement in definition.body:
                    deferred.update(id(item) for item in ast.walk(statement))
    for node in ast.walk(traversal):
        if name not in framework:
            if isinstance(node, ast.Call) and (
                isinstance(node.func, ast.Name) and node.func.id in
                    {'__import__', 'eval', 'exec', 'compile'}
                or isinstance(node.func, ast.Attribute) and node.func.attr in
                    {'import_module', 'exec_module', 'load_module', 'spec_from_file_location'}):
                raise ValueError('unprovable dynamic code loading in ' + name)
            if external:
                reflective = {'importlib', 'builtins', 'inspect', 'runpy', 'types'}
                if (isinstance(node, ast.Import) and any(
                        alias.name.split('.')[0] in reflective for alias in node.names)
                        or isinstance(node, ast.ImportFrom) and node.module
                        and node.module.split('.')[0] in reflective
                        and not (node.module == 'importlib.util'
                                 and all(alias.name == 'find_spec' for alias in node.names))):
                    raise ValueError('unprovable reflective imports in ' + name)
                if (isinstance(node, ast.Name) and node.id in {'__builtins__', '__import__', 'eval', 'exec', 'compile'}
                        or isinstance(node, ast.Attribute) and node.attr in
                        {'_getframe', 'f_builtins', 'f_globals', 'f_locals', '__globals__', '__subclasses__'}):
                    raise ValueError('unprovable dynamic code loading in ' + name)
        targets = []
        if isinstance(node, ast.Import):
            targets = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            target = resolve_name('.' * node.level + (node.module or ''), base) if node.level else node.module
            symbols = [target + '.' + alias.name for alias in node.names]
            if compute_mode and symbols and all(symbol in contract_symbols for symbol in symbols):
                contract_imports.update(symbols)
                parts = target.split('.')
                for index in range(1, len(parts) + 1):
                    module = '.'.join(parts[:index])
                    if module in modules:
                        boundary_provenance[module] = ast_identity(ast.parse(modules[module].read_bytes()))
                # Only named, measured exports form a contract boundary. A module
                # import or unmeasured export still freezes its complete closure.
                # Loading the measured export executes its parent initializers
                # too; those implementations belong to the same tested boundary.
                # A separate strategy import still visits them independently.
                continue
            targets = [target] + symbols
        for target in targets:
            if target in modules:
                # Importing a submodule executes each parent __init__ too.
                parts = target.split('.')
                for i in range(1, len(parts) + 1):
                    parent = '.'.join(parts[:i])
                    if parent in modules:
                        visit(parent, initializer=parent != target)
            elif target and target.startswith('factorlab.'):
                # Missing from-import attributes can invoke module __getattr__.
                parent = target.rpartition('.')[0]
                if parent not in modules:
                    if id(node) not in deferred:
                        raise ValueError('unresolved runtime import ' + target)
                    # Preserve existing unavailable deferred paths, not a claim
                    # that executing them succeeds. Available targets still walk.
                    sources['deferred:' + name + ':' + target] = 'absent'
                    continue
                visit(parent)

compute_files = package_compute_files(strategy.package_manifest, strategy.sources)
paths = (list(package.rglob('*.py')) if compute_files is None
         else [package / name for name in compute_files])
for path in sorted(paths):
    relative = path.relative_to(package).with_suffix('')
    parts = list(relative.parts)
    if parts[-1] == '__init__':
        parts.pop()
    visit(synthetic + ('.' + '.'.join(parts) if parts else ''), path, True)
compute_sources = dict(sources)
sources.update(boundary_provenance)
compute_mode = False
for name in ('factorlab.strategies.worker', 'factorlab.strategies.loader',
             'factorlab.strategies.decision_runtime', 'factorlab.strategies.model'):
    visit(name)

# Compatibility freezes the reachable dependency closure, not the release.
# runtime_identity and artifact_generation independently retain whole-release
# provenance and byte integrity, including modules outside this closure.
# Freeze interpreter, dependencies in the separate environment proof below.
closure_seconds = perf_counter() - started

'''
_PACKAGE_PROBE = runtime_contract.PROBE + '\n' + inspect.getsource(package_compute_files) + '\n' + _PACKAGE_PROBE

_ENVIRONMENT_PROBE = r'''
# Freeze interpreter, stdlib, extension modules and installed distribution bytes,
# not just version strings (including numerical wheels and frozen-model engines).
def file_identity(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def dependency_identity(path):
    # Only interpreter selection in installed scripts is relocatable. Never
    # resolve interpreter symlinks: another venv may share the same base binary.
    path = Path(path)
    if path.parent.resolve() != Path(sysconfig.get_path('scripts')).resolve():
        return file_identity(path)
    with path.open('rb') as stream:
        first = stream.readline()
        if not first.startswith(b'#!'):
            return file_identity(path)
        target = Path(os.fsdecode(first[2:].rstrip(b'\r\n')))
        interpreter = Path(sys.executable)
        if target.parent.resolve() != interpreter.parent.resolve() or not target.samefile(interpreter):
            raise ValueError('unproved Python entrypoint interpreter: ' + str(path))
        prefix = b'#!<verified-python>\n'
        digest = sha256(prefix)
        while block := stream.read(1024 * 1024):
            digest.update(block)
        return digest.hexdigest()


def digest_files(paths, base):
    result = {}
    for path in sorted(set(paths)):
        if path.is_file() and path.suffix != '.pyc' and '__pycache__' not in path.parts:
            result[str(path.relative_to(base))] = file_identity(path)
    return result
stdlib = Path(sysconfig.get_path('stdlib')).resolve()
stdlib_paths = [p for p in stdlib.rglob('*')
    if not {'site-packages', 'dist-packages', '__pycache__'} & set(p.relative_to(stdlib).parts)]
dependencies = {}
for dist in distributions():
    name = dist.metadata['Name'].lower().replace('_', '-')
    if name == 'factorlab':
        continue
    files = dist.files
    if files is None:
        raise ValueError('dependency has no installed file inventory: ' + name)
    dependencies[name] = dict(version=dist.version, files={str(p): dependency_identity(dist.locate_file(p))
        for p in files if not str(p).endswith('.pyc') and '__pycache__' not in str(p)
        and Path(p).name not in {'RECORD', 'direct_url.json', 'INSTALLER', 'REQUESTED'}
        and dist.locate_file(p).is_file()})
interpreter = dict(version=sys.version, implementation=platform.python_implementation(),
    machine=platform.machine(), byteorder=sys.byteorder,
    executable=file_identity(Path(sys.executable).resolve()),
    stdlib=digest_files(stdlib_paths, stdlib))
'''

_PROBE = _PACKAGE_PROBE + _ENVIRONMENT_PROBE + r'''
print(dumps(dict(binding=strategy.binding, manifest=strategy.package_manifest,
    sources=sources, compute_sources=compute_sources, contract=contract,
    contract_imports=sorted(contract_imports), compute_closure=sorted(visited),
    dependencies=dependencies, interpreter=interpreter)))
strategy.close()
'''


_AUDITED = {'factorlab.integrations.alpaca.cloud_runtime': ['3c0c73e7985841998ca310737385f5c85a125fa0afe4c37ec1de9ab7cdcf7a7d', '0483f9c54db7e2e2cb05eb1b0c12518548580b8d57418b917506270f5fbabd1b', '758241c67c0b50bec958a10cfcfe9f62cac948576a82b74e33e303d8fc500a73', '4eb54bc889fc9ffacab7e72efb3fd299c91953b06d7bba0954e752cca7cdb830', 'e6815a38fd7ba09252c0044d6f066e28b88d5ecf7caac3b1967ed3ef848cc219'], 'factorlab.integrations.binance_futures_trading.demo_cloud_backup': ['fb4039dcd58bf95d1e4481e9ce1f81c72b88a6b0380512d9750626363385943b', '20a7c27dc5744af1eadf44f56aafe64834f5500ae6087cf57f93e04c2b45d10d', '0992b8d75e099b590c93378b70ef77b5eec12cddbceced9701ce65bcb513f58d', 'ea0dd4141fadb2407269752e46d1a502e16369e1cb666aa6896108ece252ba8d', '84c2acbd8aade142db2ccbce223673d1603756d48027e62e66203183ce63c7f2'], 'factorlab.integrations.binance_futures_trading.demo_cloud_storage': ['e938109811c51c2e5f215f54530feaf0a42fe38cb9a5ce880284b1d38ea19b5e', '5241e5aee4a08254bb09740ebc1a744e1455e7e34d268bdd0d5b027cb2f1cf03', '27cbeecfd27a1c447c9c0cca4810fc53ef32312820328db346a6c33421703595', '1afb09d22617bf3980f4ffa20b81a92e14a5473dfced2969fd24090f81f3ed0b'], 'factorlab.integrations.disaster_recovery': ['cb7800a105c2ef9ea4d31d070a2d123ffee31fba6cbb7437ce0851954536fd6c', '2b2a85d3ccbe9fe6bce604cb070460bd3a8193e67cecd1c023e9787182c0f4e1', '6d4276304969c4b16d889c9479620f5b6f0a0bc95c228d9e101b0dc1dbf1dba4', 'e31b3528e3e919100a4e34fca4db68b6dc5d55d074001ed7af765d3dcff0ef86', '72a182b2d55e17f6a9bcda7349c6ff053b8e34016c46e406e1f2808484fc165e', 'e2f42fb1b49594606b2c91bf0d31dc6257f848622c53d265ecd508062598e3ab', 'b35a6600eb255ee998203ff4cbfd0b906b7a9b78c848dcc7b379226bb7feb6bb', '3bdd0ebc54f2ae5e500e4157e82deeda8c54241e8af99c45c78aa3af0d132fa4'], 'factorlab.strategies.runtime_migration': [None, '9a69fe5ee9cf96210b5eaeb8823963d37918597cd9ab79f195c0daf4ca3bd008', '4cf117b1d2ea5fbfb3d79cb4681a645ecf0483ca9dc417594b3f4393da4f66d6', '10548114fee64fc676e68c016b67f87b87cbb869c0a69526ba2296c0b66800e2', '452c779085abdeb7c840ed147e14d952aded069bd725e4801bc8af4c0e362d99', '2ab350bb7a2202926675a72b649c0efec57ae68b9982ac5cecd11fa46357821e', 'b6e3dccb438fb3684a226f48b8dbfb95e1b017c54f9e7f2a363fa32bfa4585e9', 'a1d96042244998bda243cb7e9054fce22cc4e8481412d5007906699522bc43cf', 'e6020142c739d29f96d35ffdaad59b055db595cb07f6dc3166213f1794a459a0', '0ab7501be33ca8e12418bb0a41a503136c91c5d0c92fc86c86abae74f47e7944', '73142c026721327626f734100d72b1d685e2df5672ee69d078b8f9aa7e5ff968', '9a6665e59bfee4754b78bc44a20d1a32e8a16f1a7ac0c7d405bf6aa1bde65bd6', 'af05010cb1dc5e3a0305cc158986b26f82bab3ef54200bf8af1de3042738b571'], 'factorlab.strategies.runtime_evidence': [None, '38d5368fade986cdadf07729bbce52a5a90181c2545f68fc3b5cc3bd5e812059'], 'factorlab.strategies.package_closure': [None, '86b68b6fc37404e8d2101d97b95d3a8a31267d3d6fc146baa0d24f301e3bec41']}


def probe_batch(python, packages, *, source_root=None, state_database=None):
    """Verify an environment once and bind all package proofs to its generation."""
    imports = '''
import ast
from hashlib import sha256, file_digest
from importlib.metadata import distributions
from importlib.util import resolve_name
import json
import os
from pathlib import Path
import platform
import sys
import sysconfig
from time import perf_counter
'''
    setup = '' if source_root is None else 'sys.path.insert(0, ' + repr(str(source_root)) + ')\n'
    script = (imports + setup + inspect.getsource(runtime_evidence.artifact_generation)
              + '\n' + inspect.getsource(runtime_evidence.publication_is_immutable))
    script += r'''
from factorlab.strategies.loader import SOURCE_ROOT
from factorlab.trading.storage import dumps
roots = {str(Path(sys.executable).absolute()), str(Path(sys.prefix).resolve()),
         str(Path(sysconfig.get_path('stdlib')).resolve()), str(SOURCE_ROOT / 'factorlab')}
for dist in distributions():
    if dist.metadata['Name'].lower().replace('_', '-') != 'factorlab':
        roots.add(str(Path(dist.locate_file('')).resolve()))
        for member in dist.files or ():
            path = Path(dist.locate_file(member)).absolute()
            if path.is_file() and '__pycache__' not in path.parts and path.suffix != '.pyc':
                roots.add(str(path))
environment_roots = sorted(roots)
immutable = publication_is_immutable(environment_roots)
if not immutable:
    print(dumps(dict(immutable=False)))
    sys.exit(0)
requests = json.loads(sys.argv[1])
roots.update(str(Path(package).absolute()) for package, _ in requests)
# Collapse descendants already covered by a directory, without collapsing venv
# symlinks into their base interpreter identity.
ordered = sorted(roots, key=lambda path: (len(Path(path).parts), path))
roots = []
retained = set()
for path in ordered:
    if retained.isdisjoint(Path(path).parents):
        roots.append(path)
        retained.add(Path(path))
started = perf_counter()
generation = artifact_generation(roots)
generation_seconds = perf_counter() - started
started = perf_counter()
'''
    script += _ENVIRONMENT_PROBE
    script += r'''
environment_seconds = perf_counter() - started
results = []
package_timings = []
references = []
'''
    script += inspect.getsource(package_compute_files)
    script += runtime_contract.PROBE + '\n'
    script += r'''
state_database = sys.argv[3]
batch_state = measure_state(state_database) if state_database else None
batch_contract = measure_contract([] if batch_state is None else batch_state['payloads'])
batch_contract['state'] = None if batch_state is None else {
    key: value for key, value in batch_state.items() if key != 'payloads'}
'''
    batch_probe = _PACKAGE_PROBE.replace(
        "state_contract = measure_state(state_database) if state_database else None\n"
        "contract = measure_contract([] if state_contract is None else state_contract['payloads'])\n"
        "contract['state'] = None if state_contract is None else {\n"
        "    key: value for key, value in state_contract.items() if key != 'payloads'}",
        'contract = batch_contract')
    script += 'package_probe = ' + repr(batch_probe) + '\n'
    script += r'''
for package, demo in requests:
    sys.argv = ['probe', package, sys.argv[2], 'demo' if demo else 'default', state_database]
    exec(package_probe)
    results.append(dict(binding=strategy.binding, manifest=strategy.package_manifest,
                        sources=sources, compute_sources=compute_sources, contract=contract,
                        contract_imports=sorted(contract_imports), compute_closure=sorted(visited)))
    package_timings.append(dict(worker_loading_seconds=loaded_seconds, closure_seconds=closure_seconds))
    references.append(dict(runtime_sha256=strategy.binding['runtime_sha256'],
        python=str(Path(sys.executable).absolute()), executable=str(Path(sys.executable).resolve()),
        source_root=str(SOURCE_ROOT), package=str(Path(package).resolve())))
    strategy.close()
if artifact_generation(roots) != generation:
    raise ValueError('runtime artifacts changed while collecting compatibility evidence')
print(dumps(dict(packages=results, dependencies=dependencies, interpreter=interpreter,
    generation=generation, roots=roots, references=references,
    immutable=immutable, environment_roots=environment_roots,
    timings=dict(environment_seconds=environment_seconds, generation_seconds=generation_seconds,
                 packages=package_timings))))
'''
    # argv is modified by each old-compatible package probe; retain the policy
    # argument at index 2 throughout the batch.
    output = subprocess.check_output([str(python), '-I', '-B', '-c', script,
        json.dumps([(str(package), demo) for package, demo in packages]), json.dumps(_AUDITED),
        '' if state_database is None else str(state_database)],
        text=True, timeout=max(300, 60 * len(packages)))
    result = decode(json.loads(output))
    if not result['immutable']:
        return result
    for package in result['packages']:
        package.update(dependencies=result['dependencies'], interpreter=result['interpreter'])
    return result


def probe(python, package, *, demo_validation=False, source_root=None, state_database=None):
    setup = '' if source_root is None else 'import sys; sys.path.insert(0, ' + repr(str(source_root)) + ')\n'
    output = subprocess.check_output(
        [str(python), '-I', '-B', '-c', setup + _PROBE, str(package), json.dumps(_AUDITED),
         'demo' if demo_validation else 'default', '' if state_database is None else str(state_database)],
        text=True, timeout=300)
    return decode(json.loads(output))


def require_compatible(previous, replacement, manifest):
    for result in (previous, replacement):
        if result['manifest'] != manifest:
            raise ValueError('runtime probe differs from installed package')
    binding = previous['binding']
    if dict(replacement['binding'], runtime_sha256=binding['runtime_sha256']) != binding:
        raise ValueError('runtime upgrade changes package/configuration/model identity')
    if 'contract' in previous or 'contract' in replacement:
        runtime_contract.require_contract(previous['contract'], replacement['contract'])
        if previous['sources'] != replacement['sources'] and previous['contract']['state'] is None:
            raise ValueError('changed executor requires copied-state contract evidence')
        for key in ('compute_sources', 'contract_imports'):
            if previous[key] != replacement[key]:
                raise ValueError('unproved runtime compatibility: ' + key)
        keys = ('dependencies', 'interpreter')
    else:
        keys = ('sources', 'dependencies', 'interpreter')
    for key in keys:
        if previous[key] != replacement[key]:
            raise ValueError('unproved runtime compatibility: ' + key)


def require_drained(store, package_id, events, *, runtime_pair=None):
    """Keep undecided input ownership unless its exact compute/state boundary survives."""
    retained = False
    if runtime_pair is not None:
        previous, replacement = runtime_pair
        require_compatible(previous, replacement, previous['manifest'])
        store._require_runtime_binding(package_id, previous['binding'], store._runtime_binding(package_id))
        retained = previous.get('contract', {}).get('state') is not None
    for event in events:
        if event.get('binding') != store.binding():
            continue
        if store.decision(package_id, event['event_id'], content_identity(event)) is None:
            if not retained:
                raise ValueError('previous runtime must drain frozen event ' + event['event_id'])
            for proof in runtime_pair:
                if content_identity(event) not in proof['contract']['state']['frozen_inputs']:
                    raise ValueError('frozen input changed after runtime preparation')


def _events(root, market, store, package_id):
    if market == 'alpaca':
        binding = store.binding()
        binding_key = [[field, binding[field]] for field in sorted(binding)]
        for path in sorted((root / 'events').glob('*.json')):
            event = decode(json.loads(path.read_bytes()))
            key = sha256(dumps([binding_key, package_id, event['event_id']]).encode()).hexdigest()
            if path.stem == key:
                yield event
        if store.instance_id == 'V69_CAUSAL':
            for path in sorted((root / 'signals').glob('*.native.json')):
                yield decode(json.loads(path.read_bytes()))
    else:
        from factorlab.integrations.binance_futures_trading.demo_runtime import journal_id
        path = root / journal_id(store.binding()['account_id']) / 'controller.sqlite3'
        if path.is_file():
            with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='demo_instance_inputs'").fetchone():
                    for payload, in db.execute('SELECT payload FROM demo_instance_inputs '
                            'WHERE instance_id=? AND package_id=?', (store.instance_id, package_id)):
                        yield decode(json.loads(payload))


P18_ALPACA_FINANCIAL_TRANSITION = 'P18_ALPACA_FINANCIAL_TRANSITION'
_P18_ALPACA_ENDPOINTS = {'35a97f8950ae7b8b813ee47d49e07240f0cb0991a4c99a2f8ca8b07ad763aa8f': [{'sources': 'b39e4b58a51c5dc7d26722b8d07722d931a2607d1740711bbad96887de9e0950', 'compute_closure': '1d616a9bed4ae5724978df38f45d5e62ba80290bdc1fb295f71a14e344a9f287'}, {'sources': '0d4caf0aa96309f7f2eed8062708cd044fd62706fc33af64d81fa346f944dffa', 'compute_closure': 'e54b5d2f7f4427671926e2d305bf71cf16bb55c6d0fc2ae983d3d548aa491db8'}], '5a3b721c53b3edfa14475baea1751c91b32c8fcc51ece847c52409dea46a3ee3': [{'sources': 'd988135f555090949f905dc78a459cccb5fe5f7f40878501e421d5b541fdbdc5', 'compute_closure': '0cb6dac58306611eae5a0c2bfdb148593bffa5aed2f42f88b8bd63df271a2e2c'}, {'sources': '94f684d5e4fb132df395cf528a5bc62447e56e2439cc8cbc45b557041664a9e7', 'compute_closure': '621d0f59505b566d3a36cf351de2dbeab94c082e444a2d89752824321d0758c0'}], '71d2dd9b25317e28d0b9d04d860ca3455d4abcd38d157932dd55d7711cd2c5b7': [{'sources': 'a87d7289ec95c9a3cb000d4a9aaae4347900e2605b7698b94996fdd8e428fa37', 'compute_closure': '1d616a9bed4ae5724978df38f45d5e62ba80290bdc1fb295f71a14e344a9f287'}, {'sources': 'dc91fee5fa5f708534ff8d2fc49a93ef6490ff50102ac19427e4d627256ca8bb', 'compute_closure': 'e54b5d2f7f4427671926e2d305bf71cf16bb55c6d0fc2ae983d3d548aa491db8'}], 'd5271af9f9af861310efef862e1d5315137e2715a9cc7202565d81812f0eb3c5': [{'sources': '992bff042af4471e347e26f91a6ba40507323ef1934ed1dbf54086d798da8944', 'compute_closure': 'ddf192c1ffa39f410b0fb8d623260efb36ab5e35b7adf89b752ae05761989ad1'}, {'sources': '8b2ed4e66aac3378df13fe0669bceb831ef0dc4ca636338e78f7d9c2ce3bae6f', 'compute_closure': '8e3d182240a35592ae79a5d0049ab1efdb759b2d6175aab01a223dd4a2a6f671'}]}


P17_05_ALPACA_PRODUCTION_TRANSITION = 'P17_05_ALPACA_PRODUCTION_TRANSITION'
P17_05_ALPACA_PRODUCTION_ROLLBACK = 'P17_05_ALPACA_PRODUCTION_ROLLBACK'
_P17_05_ALPACA_ENDPOINTS = {
    'd5271af9f9af861310efef862e1d5315137e2715a9cc7202565d81812f0eb3c5': [
        {'sources': '8b2ed4e66aac3378df13fe0669bceb831ef0dc4ca636338e78f7d9c2ce3bae6f', 'compute_closure': '8e3d182240a35592ae79a5d0049ab1efdb759b2d6175aab01a223dd4a2a6f671'},
        {'sources': '33bfbc5d0b7606c9e23f5261ec31e3e6f1322dec853aa5392d507750767c8421', 'compute_closure': '8e3d182240a35592ae79a5d0049ab1efdb759b2d6175aab01a223dd4a2a6f671'}],
    '35a97f8950ae7b8b813ee47d49e07240f0cb0991a4c99a2f8ca8b07ad763aa8f': [
        {'sources': '0d4caf0aa96309f7f2eed8062708cd044fd62706fc33af64d81fa346f944dffa', 'compute_closure': 'e54b5d2f7f4427671926e2d305bf71cf16bb55c6d0fc2ae983d3d548aa491db8'},
        {'sources': 'fb2f9a1c061b07a978602e2526377101a4caabbc751a42f37baa742e0a478da4', 'compute_closure': 'e54b5d2f7f4427671926e2d305bf71cf16bb55c6d0fc2ae983d3d548aa491db8'}],
    '71d2dd9b25317e28d0b9d04d860ca3455d4abcd38d157932dd55d7711cd2c5b7': [
        {'sources': 'dc91fee5fa5f708534ff8d2fc49a93ef6490ff50102ac19427e4d627256ca8bb', 'compute_closure': 'e54b5d2f7f4427671926e2d305bf71cf16bb55c6d0fc2ae983d3d548aa491db8'},
        {'sources': '72cea1207b8d9e4491978dff12d582ed82cfcef951c3dc82c1b07d7d0d581ab1', 'compute_closure': 'e54b5d2f7f4427671926e2d305bf71cf16bb55c6d0fc2ae983d3d548aa491db8'}],
    '5a3b721c53b3edfa14475baea1751c91b32c8fcc51ece847c52409dea46a3ee3': [
        {'sources': '94f684d5e4fb132df395cf528a5bc62447e56e2439cc8cbc45b557041664a9e7', 'compute_closure': '621d0f59505b566d3a36cf351de2dbeab94c082e444a2d89752824321d0758c0'},
        {'sources': 'd0ac0a65c412a477f13e6918bd20ce32036d9d259e261610d132dc15e694efbf', 'compute_closure': '621d0f59505b566d3a36cf351de2dbeab94c082e444a2d89752824321d0758c0'}],
}


P17_05_RECEIPT_SCIPY_TRANSITION = 'P17_05_RECEIPT_SCIPY_TRANSITION'
P17_05_RECEIPT_SCIPY_ROLLBACK = 'P17_05_RECEIPT_SCIPY_ROLLBACK'
_P17_05_SCIPY_IDENTITY = '3b0ab07fb9a6ea737357119e41107cd101939f464847a469dc909f8a106021c8'
_P17_05_RECEIPT_SCIPY_ENDPOINTS = {
    '35a97f8950ae7b8b813ee47d49e07240f0cb0991a4c99a2f8ca8b07ad763aa8f': [
        {'sources': 'fb2f9a1c061b07a978602e2526377101a4caabbc751a42f37baa742e0a478da4', 'compute_closure': 'e54b5d2f7f4427671926e2d305bf71cf16bb55c6d0fc2ae983d3d548aa491db8'},
        {'sources': '43e8253122bf48acd2379d908014977f51b3db8038730cc81d64cef0c371fc42', 'compute_closure': '19327f23456507840d9f95abbfd3c5a7f89d32b710b7d616348039c4dd380545'}],
    '5a3b721c53b3edfa14475baea1751c91b32c8fcc51ece847c52409dea46a3ee3': [
        {'sources': 'd0ac0a65c412a477f13e6918bd20ce32036d9d259e261610d132dc15e694efbf', 'compute_closure': '621d0f59505b566d3a36cf351de2dbeab94c082e444a2d89752824321d0758c0'},
        {'sources': 'c0b023e73eea2fcacb7c83e760808a3b77899c711fbbccf044f20a4b4239bd67', 'compute_closure': '0a0a8d51b8af27bd1b56be7eaa4f5c5766b9070c5339ef7436f0328431a2b716'}],
    '71d2dd9b25317e28d0b9d04d860ca3455d4abcd38d157932dd55d7711cd2c5b7': [
        {'sources': '72cea1207b8d9e4491978dff12d582ed82cfcef951c3dc82c1b07d7d0d581ab1', 'compute_closure': 'e54b5d2f7f4427671926e2d305bf71cf16bb55c6d0fc2ae983d3d548aa491db8'},
        {'sources': '0fc73d824abef92974bc3b2b43ac05efdac091940b242f3203c0ddd42d2b22f7', 'compute_closure': '19327f23456507840d9f95abbfd3c5a7f89d32b710b7d616348039c4dd380545'}],
    'd5271af9f9af861310efef862e1d5315137e2715a9cc7202565d81812f0eb3c5': [
        {'sources': '33bfbc5d0b7606c9e23f5261ec31e3e6f1322dec853aa5392d507750767c8421', 'compute_closure': '8e3d182240a35592ae79a5d0049ab1efdb759b2d6175aab01a223dd4a2a6f671'},
        {'sources': 'f7d26e0d16a22ec5bdac87f52f94404226f3caf95d6e895a04d5e61fb969f268', 'compute_closure': 'f0fbfd756d51cbc0ba794f637d8c607a99a7c399e71ab4db04468e7614daa3e4'}],
}


P17_05_ANNOUNCEMENT_TRANSITION = 'P17_05_ANNOUNCEMENT_TRANSITION'
P17_05_ANNOUNCEMENT_ROLLBACK = 'P17_05_ANNOUNCEMENT_ROLLBACK'
_P17_05_ANNOUNCEMENT_ENDPOINTS = {
    package: [pair[1], dict(pair[1], sources=source)]
    for package, source in {
        '35a97f8950ae7b8b813ee47d49e07240f0cb0991a4c99a2f8ca8b07ad763aa8f': '415cba5cc420653f71dbb967af70417a5a911d84f891731e656f18628f5afead',
        '5a3b721c53b3edfa14475baea1751c91b32c8fcc51ece847c52409dea46a3ee3': 'edf4651df3b2fb9f8be3e91df0b2d0e68c4153e20c0a5cd9b427f11c630e203f',
        '71d2dd9b25317e28d0b9d04d860ca3455d4abcd38d157932dd55d7711cd2c5b7': 'a56fb9887bd0dfc575f119ca013c7495e8856d4a41d66a75c614ba75a22c2088',
        'd5271af9f9af861310efef862e1d5315137e2715a9cc7202565d81812f0eb3c5': '0ff39944dcc8a2e5730431eca1caf37a748d52f806e5f782825b841986d247b4',
    }.items()
    for pair in [_P17_05_RECEIPT_SCIPY_ENDPOINTS[package]]
}


def _transition_endpoints(qualification):
    if qualification in (P17_05_ANNOUNCEMENT_TRANSITION, P17_05_ANNOUNCEMENT_ROLLBACK):
        if qualification == P17_05_ANNOUNCEMENT_ROLLBACK:
            return {package: list(reversed(pair)) for package, pair in _P17_05_ANNOUNCEMENT_ENDPOINTS.items()}
        return _P17_05_ANNOUNCEMENT_ENDPOINTS
    if qualification in (P17_05_RECEIPT_SCIPY_TRANSITION, P17_05_RECEIPT_SCIPY_ROLLBACK):
        if qualification == P17_05_RECEIPT_SCIPY_ROLLBACK:
            return {package: list(reversed(pair)) for package, pair in _P17_05_RECEIPT_SCIPY_ENDPOINTS.items()}
        return _P17_05_RECEIPT_SCIPY_ENDPOINTS
    if qualification == P18_ALPACA_FINANCIAL_TRANSITION:
        return _P18_ALPACA_ENDPOINTS
    if qualification in (P17_05_ALPACA_PRODUCTION_TRANSITION, P17_05_ALPACA_PRODUCTION_ROLLBACK):
        if not _P17_05_ALPACA_ENDPOINTS:
            raise ValueError('production transition endpoints are not qualified')
        if qualification == P17_05_ALPACA_PRODUCTION_ROLLBACK:
            return {package: list(reversed(pair)) for package, pair in _P17_05_ALPACA_ENDPOINTS.items()}
        return _P17_05_ALPACA_ENDPOINTS
    raise ValueError('unsupported named runtime transition')


def _require_population(active, market, qualification):
    if qualification is None:
        return
    endpoints = _transition_endpoints(qualification)
    if market != 'alpaca':
        raise ValueError('unsupported named runtime transition')
    packages = [row['package_id'] for row in active.values()]
    if len(packages) != 4 or set(packages) != set(endpoints):
        raise ValueError('exact four-package Alpaca population required')


def _require_transition(previous, replacement, manifest, qualification):
    if qualification is None:
        return require_compatible(previous, replacement, manifest)
    endpoints = _transition_endpoints(qualification).get(manifest['package_id'])
    if endpoints is None:
        raise ValueError('original Alpaca package required')
    for proof, endpoint in zip((previous, replacement), endpoints, strict=True):
        if (content_identity(proof['sources']) != endpoint['sources']
                or content_identity(proof['compute_closure']) != endpoint['compute_closure']):
            raise ValueError('unsupported exact Alpaca source or compute closure endpoint')
    qualified = dict(replacement, sources=previous['sources'])
    if qualification in (P17_05_RECEIPT_SCIPY_TRANSITION, P17_05_RECEIPT_SCIPY_ROLLBACK):
        older, newer = ((replacement, previous) if qualification == P17_05_RECEIPT_SCIPY_ROLLBACK
                        else (previous, replacement))
        old_dependencies, new_dependencies = older['dependencies'], newer['dependencies']
        scipy = new_dependencies.get('scipy')
        if ('scipy' in old_dependencies or scipy is None or scipy['version'] != '1.17.1'
                or content_identity(scipy) != _P17_05_SCIPY_IDENTITY
                or {name: proof for name, proof in new_dependencies.items() if name != 'scipy'} != old_dependencies):
            raise ValueError('unsupported exact SciPy dependency transition')
        qualified['dependencies'] = previous['dependencies']
    require_compatible(previous, qualified, manifest)


def _migrate_full(root, previous_python, *, market, releases=None, previous_source=None,
                  qualification=None, expected=None):
    root = Path(root).resolve(strict=True)
    if market == 'alpaca':
        from factorlab.integrations.alpaca.cloud_runtime import owner_lock, private_root
        root = private_root(root)
        lock = owner_lock(root)
        database = root / 'deployments.sqlite3'
    elif market == 'binance':
        from factorlab.integrations.binance_futures_trading.demo_runtime import operator_lock
        lock = operator_lock(root)
        database = root / 'strategy-deployment.sqlite3'
    else:
        raise ValueError('unknown market')
    releases = Path(releases) if releases is not None else root / 'strategy-releases'
    with lock:
        if not database.is_file():
            _require_population({}, market, qualification)
            return []
        with closing(DeploymentStore(database)) as registry, registry.atomic():
            active = _active(registry)
            _require_population(active, market, qualification)
            if expected is not None and active != expected['active']:
                raise ValueError('active instance population or package binding changed after preparation')
            previous_options = dict(state_database=database)
            if previous_source is not None:
                previous_options['source_root'] = previous_source
            prepared = []
            for owner, in registry.db.execute('SELECT instance_id FROM strategy_registry WHERE binding IS NOT NULL'):
                view = copy(registry)
                view.instance_id = owner
                package_id = view.snapshot()['active']
                if package_id is None:
                    continue
                if (view.pending() is not None or view.activation_callback() is not None
                        or view.outstanding(package_id)):
                    raise ValueError('runtime upgrade requires stable instance ' + owner)
                manifest = view.manifest(package_id)
                package = releases / package_id
                if manifest.get('validation_scope') == 'DEMO_ONLY':
                    if market != 'binance':
                        raise ValueError('Demo-only runtime admission requires the Binance Demo owner')
                    previous = probe(previous_python, package, demo_validation=True, **previous_options)
                    replacement = probe(sys.executable, package, demo_validation=True, state_database=database)
                else:
                    previous = probe(previous_python, package, **previous_options)
                    replacement = probe(sys.executable, package, state_database=database)
                _require_transition(previous, replacement, manifest, qualification)
                view._require_runtime_binding(package_id, previous['binding'], view._runtime_binding(package_id))
                require_drained(view, package_id, _events(root, market, view, package_id),
                                runtime_pair=(previous, replacement) if qualification is None else None)
                if qualification is not None:
                    if expected is not None and [previous, replacement] != expected['pairs'][package_id]:
                        raise ValueError('runtime evidence changed after preparation')
                    if view.outstanding(package_id):
                        raise ValueError('runtime upgrade requires fully acknowledged stable instance ' + owner)
                    view._require_runtime_binding(package_id, previous['binding'], view._runtime_binding(package_id))
                prepared.append((view, package_id, previous['binding'], replacement['binding']))
            # Verify all instances before admission. Each additive, idempotent
            # receipt retains the original binding, including on interruption.
            result = []
            for view, package_id, previous, replacement in prepared:
                created = view.admit_runtime_upgrade(package_id, previous, replacement)
                result.append(dict(instance_id=view.instance_id, package_id=package_id,
                    previous_runtime_sha256=previous['runtime_sha256'],
                    runtime_sha256=replacement['runtime_sha256'], admission_created=created))
            return result


def _market(root, market):
    root = Path(root).resolve(strict=True)
    if market == 'alpaca':
        from factorlab.integrations.alpaca.cloud_runtime import owner_lock, private_root
        root = private_root(root)
        return root, root / 'deployments.sqlite3', lambda: owner_lock(root)
    if market == 'binance':
        from factorlab.integrations.binance_futures_trading.demo_runtime import operator_lock
        return root, root / 'strategy-deployment.sqlite3', lambda: operator_lock(root)
    raise ValueError('unknown market')


def _active(registry):
    result = {}
    for owner, in registry.db.execute(
            'SELECT instance_id FROM strategy_registry WHERE binding IS NOT NULL ORDER BY instance_id'):
        view = copy(registry)
        view.instance_id = owner
        package = view.snapshot()['active']
        if package is not None:
            result[owner] = dict(package_id=package, binding=view.binding(), manifest=view.manifest(package))
    return result


@contextmanager
def runtime_reference_lock(root):
    """Serialize artifact pin publication with retention; acquire after Owner if both are used."""
    import fcntl
    with (Path(root) / 'runtime-admissions.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


@contextmanager
def _preparation_operation(root, market):
    import fcntl
    root, _, _ = _market(root, market)
    with (root / 'runtime-preparation.lock').open('a') as operation:
        fcntl.flock(operation, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def prepare(root, previous_python, *, market, releases=None, previous_source=None, qualification=None):
    """Prepare byte-bound compatibility without holding the market owner lock."""
    with _preparation_operation(root, market):
        return _prepare(root, previous_python, market=market, releases=releases,
                        previous_source=previous_source, qualification=qualification)


def _prepare(root, previous_python, *, market, releases=None, previous_source=None, qualification=None):
    root, database, _ = _market(root, market)
    releases = Path(releases) if releases is not None else root / 'strategy-releases'
    with runtime_reference_lock(root):
        active = {}
        if database.is_file():
            with closing(DeploymentStore(database)) as registry:
                registry.db.execute('BEGIN')
                active = _active(registry)
                registry.db.rollback()
        _require_population(active, market, qualification)
        references = root / 'runtime-admissions'
        references.mkdir(exist_ok=True, mode=0o700)
        path = references / (uuid4().hex + '.json')
        if not active:
            batch = dict(packages=[], dependencies={}, interpreter={}, generation={}, roots=[])
            proof = dict(active={}, previous=batch, replacement=batch, market=market)
            path.write_text(json.dumps(dict(status='prepared', paths=[], references=[],
                proof=json.loads(dumps(proof)))))
            return dict(active={}, previous=batch, replacement=batch, pairs={}, reference_path=path)
        # A failed/interrupted preparation retains its input pins until explicit
        # abandonment, so retention cannot invalidate an in-flight proof.
        describe = ('import json,sys; from pathlib import Path; '
            + ('' if previous_source is None else 'sys.path.insert(0, ' + repr(str(previous_source)) + '); ')
            + 'from factorlab.strategies.loader import SOURCE_ROOT; '
              'print(json.dumps([str(SOURCE_ROOT),str(Path(sys.prefix).resolve()),'
              'str(Path(sys.executable).resolve())]))')
        old_paths = json.loads(subprocess.check_output(
            [str(previous_python), '-I', '-B', '-c', describe], text=True, timeout=30))
        pins = [str(Path(previous_python).absolute()), str(Path(sys.executable).absolute()),
                str(SOURCE_ROOT), str(Path(sys.executable).resolve()), *old_paths]
        pins.extend(str((releases / row['package_id']).resolve()) for row in active.values())
        path.write_text(json.dumps(dict(status='preparing', market=market, paths=pins, references=[])))
    requests = sorted({(str(releases / row['package_id']),
                        row['manifest'].get('validation_scope') == 'DEMO_ONLY') for row in active.values()})
    if market != 'binance' and any(demo for _, demo in requests):
        raise ValueError('Demo-only runtime admission requires the Binance Demo owner')
    previous = probe_batch(previous_python, requests, source_root=previous_source, state_database=database)
    same_runtime = (str(Path(previous_python).absolute()) == str(Path(sys.executable).absolute())
                    and Path(old_paths[0]).resolve() == SOURCE_ROOT.resolve())
    replacement = previous if same_runtime else probe_batch(sys.executable, requests,
        source_root=SOURCE_ROOT, state_database=database)
    if not previous['immutable'] or not replacement['immutable']:
        full = dict(previous_python=str(previous_python), previous_source=None if previous_source is None else str(previous_source),
                    releases=str(releases))
        proof = dict(full=full, market=market)
        if qualification is not None:
            pairs = {}
            for package, demo in requests:
                old = probe(previous_python, package, demo_validation=demo, source_root=previous_source,
                            state_database=database)
                new = probe(sys.executable, package, demo_validation=demo, source_root=SOURCE_ROOT,
                            state_database=database)
                _require_transition(old, new, old['manifest'], qualification)
                pairs[old['manifest']['package_id']] = [old, new]
            proof.update(active=active, pairs=pairs, qualification=qualification)
        with runtime_reference_lock(root):
            payload = json.loads(path.read_text())
            payload.update(status='prepared', proof=json.loads(dumps(proof)))
            temp = path.with_suffix('.next')
            temp.write_text(json.dumps(payload))
            os.replace(temp, path)
        return dict({key: value for key, value in proof.items() if key != 'market'}, reference_path=path)
    pairs = {}
    for old, new in zip(previous['packages'], replacement['packages'], strict=True):
        _require_transition(old, new, old['manifest'], qualification)
        pairs[old['manifest']['package_id']] = (old, new)
    refs = previous['references'] + replacement['references']
    batches = []
    for batch in (previous, replacement):
        batches.append(dict(batch, packages=[{key: value for key, value in package.items()
            if key not in {'dependencies', 'interpreter'}} for package in batch['packages']]))
    payload = dict(status='prepared', paths=sorted(set(pins + [value for ref in refs
        for key, value in ref.items() if key != 'runtime_sha256'])), references=refs,
        proof=json.loads(dumps(dict(active=active, previous=batches[0], replacement=batches[1],
                                    releases=str(releases), market=market, qualification=qualification))))
    with runtime_reference_lock(root):
        temp = path.with_suffix('.next')
        temp.write_text(json.dumps(payload))
        os.replace(temp, path)
    return dict(active=active, previous=previous, replacement=replacement, pairs=pairs,
                releases=str(releases), reference_path=path, qualification=qualification)


def admit(root, prepared, *, market):
    with _preparation_operation(root, market):
        return _admit(root, prepared, market=market)


def _admit(root, prepared, *, market):
    if prepared is None:
        return []
    if 'admitted' in prepared:
        return prepared['admitted']
    if json.loads(prepared['reference_path'].read_text()).get('status') == 'abandoned':
        raise ValueError('runtime preparation was abandoned')
    root, database, lock = _market(root, market)
    qualification = prepared.get('qualification')
    if 'full' in prepared:
        options = {} if qualification is None else dict(qualification=qualification, expected=prepared)
        result = _migrate_full(root, market=market, **prepared['full'], **options)
        _record_admission(root, prepared, result, market=market)
        return result
    with lock(), closing(DeploymentStore(database)) as registry, registry.atomic():
        for batch in (prepared['previous'], prepared['replacement']):
            if batch['roots'] and not runtime_evidence.publication_is_immutable(batch['environment_roots']):
                raise ValueError('runtime publication is no longer immutable')
            runtime_evidence.require_artifacts(batch['generation'], batch['roots'])
        if _active(registry) != prepared['active']:
            raise ValueError('active instance population or package binding changed after preparation')
        _require_population(prepared['active'], market, qualification)
        views = []
        for owner, row in prepared['active'].items():
            view = copy(registry)
            view.instance_id = owner
            package_id = row['package_id']
            if (view.pending() is not None or view.activation_callback() is not None
                    or view.outstanding(package_id)):
                raise ValueError('runtime upgrade requires fully acknowledged stable instance ' + owner)
            old, new = prepared['pairs'][package_id]
            if 'contract' in new:
                current_state = runtime_contract.measure_state(database)
                current_state.pop('payloads')
                if new['contract']['state'] != current_state:
                    raise ValueError('runtime checkpoint changed after preparation')
            installed, _ = read_package(Path(prepared['releases']) / package_id)
            if installed != new['manifest']:
                raise ValueError('package changed after runtime preparation')
            _require_transition(old, new, view.manifest(package_id), qualification)
            view._require_runtime_binding(package_id, old['binding'], view._runtime_binding(package_id))
            require_drained(view, package_id, _events(root, market, view, package_id),
                            runtime_pair=(old, new) if qualification is None else None)
            views.append((view, package_id, old['binding'], new['binding']))
        result = []
        for view, package_id, old, new in views:
            created = view.admit_runtime_upgrade(package_id, old, new)
            result.append(dict(instance_id=view.instance_id, package_id=package_id,
                previous_runtime_sha256=old['runtime_sha256'], runtime_sha256=new['runtime_sha256'],
                admission_created=created))
    _record_admission(root, prepared, result, market=market)
    return result


def _record_admission(root, prepared, result, *, market):
    with runtime_reference_lock(root):
        path = prepared['reference_path']
        payload = json.loads(path.read_text())
        payload.pop('proof', None)
        payload.update(status='admitted', market=market, admitted=result)
        if prepared.get('qualification') is not None:
            payload['qualification'] = prepared['qualification']
            payload['endpoints'] = _transition_endpoints(prepared['qualification'])
        temp = path.with_suffix('.next')
        temp.write_text(json.dumps(payload))
        os.replace(temp, path)
    return result


def abandon_preparation(root, path, *, market):
    """Release an uncommitted preparation's pins while excluding active operations."""
    root, _, owner_lock = _market(root, market)
    path = Path(path).resolve(strict=True)
    if path.parent != (root / 'runtime-admissions').resolve(strict=True):
        raise ValueError('preparation must belong to this account state root')
    with _preparation_operation(root, market), owner_lock(), runtime_reference_lock(root):
        payload = json.loads(path.read_text())
        if payload['status'] not in {'preparing', 'prepared', 'abandoned'}:
            raise ValueError('only uncommitted runtime preparations may be abandoned')
        recorded_market = payload.get('market')
        if recorded_market is None:
            recorded_market = decode(payload['proof'])['market']
        if recorded_market != market:
            raise ValueError('preparation market changed')
        temp = path.with_suffix('.next')
        temp.write_text(json.dumps(dict(status='abandoned', market=market, paths=[], references=[])))
        os.replace(temp, path)
    return dict(preparation=str(path), status='abandoned')


def read_preparation(root, path, *, market):
    root, _, _ = _market(root, market)
    path = Path(path).resolve(strict=True)
    if path.parent != (root / 'runtime-admissions').resolve(strict=True):
        raise ValueError('preparation must belong to this account state root')
    payload = json.loads(path.read_text())
    if payload.get('status') == 'abandoned':
        raise ValueError('runtime preparation was abandoned')
    if payload.get('status') == 'admitted':
        if payload['market'] != market:
            raise ValueError('preparation market changed')
        return dict(admitted=payload['admitted'])
    prepared = decode(payload['proof'])
    if prepared.pop('market') != market:
        raise ValueError('preparation market changed')
    if 'full' in prepared:
        return dict(prepared, reference_path=path)
    pairs = {}
    for old, new in zip(prepared['previous']['packages'], prepared['replacement']['packages'], strict=True):
        for package, batch in ((old, prepared['previous']), (new, prepared['replacement'])):
            package.update(dependencies=batch['dependencies'], interpreter=batch['interpreter'])
        _require_transition(old, new, old['manifest'], prepared.get('qualification'))
        pairs[old['manifest']['package_id']] = old, new
    return dict(prepared, pairs=pairs, reference_path=path)


def migrate(root, previous_python, *, market, releases=None, previous_source=None, qualification=None):
    if sys.platform != 'linux':
        if previous_source is not None:
            raise ValueError('explicit source runtime preparation requires Linux')
        return _migrate_full(root, previous_python, market=market, releases=releases,
                             qualification=qualification)
    return admit(root, prepare(root, previous_python, market=market, releases=releases,
                              previous_source=previous_source, qualification=qualification), market=market)


def register_runtime_reference(root, python, *, source_root, expected_runtime_sha256, market):
    """Record an operator-selected historical deployment after checking its source identity.

    This recovers retention provenance, not interpreter compatibility evidence;
    the selected interpreter/source pair must come from deployment records.
    """
    root, _, _ = _market(root, market)
    script = ('import json,sys; from pathlib import Path; sys.path.insert(0, '
        + repr(str(source_root)) + '); '
        'from factorlab.strategies.loader import SOURCE_ROOT,runtime_identity; '
        'print(json.dumps(dict(runtime_sha256=runtime_identity(),source_root=str(SOURCE_ROOT),'
        'python=str(Path(sys.executable).absolute()),executable=str(Path(sys.executable).resolve()))))')
    with runtime_reference_lock(root):
        reference = json.loads(subprocess.check_output(
            [str(python), '-I', '-B', '-c', script], text=True, timeout=60))
        if reference['runtime_sha256'] != expected_runtime_sha256:
            raise ValueError('historical deployment source identity differs from registered runtime')
        folder = root / 'runtime-admissions'
        folder.mkdir(exist_ok=True, mode=0o700)
        path = folder / ('reference-' + content_identity(reference) + '.json')
        payload = dict(status='reference', paths=[value for key, value in reference.items()
            if key != 'runtime_sha256'], references=[reference])
        temp = path.with_suffix('.next')
        temp.write_text(json.dumps(payload))
        os.replace(temp, path)
    return reference


def runtime_references(root, *, market):
    """Return pinned artifacts and historical runtime identities without path evidence."""
    root, database, _ = _market(root, market)
    paths, known, required = set(), set(), set()
    for path in sorted((root / 'runtime-admissions').glob('*.json')):
        payload = json.loads(path.read_text())
        paths.update(payload['paths'])
        known.update(ref['runtime_sha256'] for ref in payload['references'])
    if database.is_file():
        with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)) as db:
            for binding, in db.execute('SELECT binding FROM instance_runtime_bindings'):
                required.add(decode(json.loads(binding))['runtime_sha256'])
            for current, previous in db.execute(
                    'SELECT runtime_sha256,previous_runtime_sha256 FROM instance_runtime_admissions'):
                required.update((current, previous))
    return dict(paths=sorted(paths), unresolved_runtime_sha256=sorted(required - known))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state-root', required=True, type=Path)
    parser.add_argument('--previous-python', type=Path)
    parser.add_argument('--previous-source', type=Path)
    parser.add_argument('--market', required=True, choices=('alpaca', 'binance'))
    parser.add_argument('--releases', type=Path)
    parser.add_argument('--qualification', choices=(P18_ALPACA_FINANCIAL_TRANSITION,
                                                   P17_05_ALPACA_PRODUCTION_TRANSITION,
                                                   P17_05_ALPACA_PRODUCTION_ROLLBACK,
                                                   P17_05_RECEIPT_SCIPY_TRANSITION,
                                                   P17_05_RECEIPT_SCIPY_ROLLBACK,
                                                   P17_05_ANNOUNCEMENT_TRANSITION,
                                                   P17_05_ANNOUNCEMENT_ROLLBACK))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--prepare', action='store_true')
    mode.add_argument('--admit-prepared', type=Path)
    mode.add_argument('--abandon-prepared', type=Path)
    args = parser.parse_args()
    if args.abandon_prepared is not None:
        result = abandon_preparation(args.state_root, args.abandon_prepared, market=args.market)
    elif args.admit_prepared is not None:
        result = admit(args.state_root, read_preparation(args.state_root, args.admit_prepared,
            market=args.market), market=args.market)
    else:
        if args.previous_python is None:
            parser.error('--previous-python is required for preparation')
        if args.prepare:
            prepared = prepare(args.state_root, args.previous_python, market=args.market,
                               releases=args.releases, previous_source=args.previous_source,
                               qualification=args.qualification)
            result = dict(preparation=str(prepared['reference_path']) if prepared is not None else None)
        else:
            result = migrate(args.state_root, args.previous_python, market=args.market,
                             releases=args.releases, previous_source=args.previous_source,
                               qualification=args.qualification)
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()
