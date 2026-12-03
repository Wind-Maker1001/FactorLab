"""Trusted, non-executing analysis of runtime dependencies and necessary PR tests."""
import argparse
import ast
from dataclasses import dataclass, field
import fnmatch
import importlib.util
import json
from pathlib import Path, PurePosixPath
import re
import subprocess

_platform_spec = importlib.util.spec_from_file_location(
    'trusted_platform_contract', Path(__file__).with_name('platform_contract.py'))
_platform_contract = importlib.util.module_from_spec(_platform_spec)
_platform_spec.loader.exec_module(_platform_contract)
POSIX_NODES = _platform_contract.POSIX_NODES
WINDOWS_NODES = _platform_contract.WINDOWS_NODES


FLAGS = ('current', 'locking', 'package', 'review')
CONTROL_ROOTS = ('.github/', 'tools/ci/', 'tests/security/')
CONTROL_FILES = {'pytest.ini', 'tox.ini', '.gitattributes', '.gitignore', 'setup.cfg', 'conftest.py',
                 'docs/ci/CI_BASELINE_FAILURE_MATRIX.csv', 'docs/ci/source-integrity-inventory.json'}
PACKAGE_FILES = {'pyproject.toml', 'MANIFEST.in', 'setup.py'}
DOC_SUFFIXES = {'.md', '.rst', '.txt', '.json', '.csv', '.xml'}
DYNAMIC_CALLS = {'import_module', '__import__', 'spec_from_file_location',
                 'SourceFileLoader', 'exec', 'eval', 'run_path', 'run_module'}
# The demo imports only these package-relative entry points.
DYNAMIC_SCOPES = {'src/factorlab/demo.py': (
    'src/factorlab/factors/registry.py', 'src/factorlab/dataset/builder.py',
    'src/factorlab/universe/filters.py', 'src/factorlab/validation/',
    'src/factorlab/backtest/', 'src/factorlab/metrics/',
    'src/factorlab/reports/', 'src/factorlab/_identity.py'),
    'tools/migration/installed_smoke.py': ('src/factorlab/',)}
READ_CALLS = {'open', 'read_text', 'read_bytes', 'read_csv', 'read_json', 'read_parquet',
              'read_feather', 'read_pickle', 'read_excel', 'loadtxt', 'genfromtxt',
              'is_file', 'is_dir', 'exists', 'glob', 'rglob', 'iterdir'}
CAPABILITY_ENTRIES = {
    'cloud-software': ('tests/integrations/test_demo_cloud_runtime.py',
                       'tests/integrations/test_demo_cloud_monitor.py',
                       'tests/integrations/test_demo_v2_execute_health.py',
                       'tests/integrations/test_demo_native_order_projection.py',
                       'tests/integrations/test_demo_acknowledged_bar_replay.py',
                       'tests/integrations/test_p18_host_lifecycle_qualification.py',
                       'tests/integrations/test_demo_cloud_storage.py',
                       'tests/integrations/test_demo_cloud_credentials.py',
                       'tests/integrations/test_demo_cloud_backup.py',
                       'tests/integrations/test_binance_demo_runtime.py',
                       'tests/integrations/test_demo_continuous_campaign.py',
                       'tests/integrations/test_demo_grid_supervisor.py',
                       'tests/integrations/test_demo_observability.py',
                       'tests/integrations/test_strategy_deployment_s03.py',
                       'tests/integrations/test_unified_cloud_strategy_s04.py'),
    'cloud-systemd': ('tools/ci/demo_cloud_systemd.py', 'tools/ci/demo_execute_systemd.py',
                      'tests/integrations/test_demo_cloud_backup_systemd.py', 'deploy/systemd/'),
    'cloud-lightweight': ('tools/ci/binance_mailbox_acceptance.py',
                          'requirements/execution-binance.txt', 'requirements/execution-tradfi.txt'),
    'cloud-resources': ('tests/integrations/acceptance_runtime_capacity_linux.py',
                        'tools/evidence/runtime_capacity.py', 'tests/test_runtime_capacity.py',
                        'tests/integrations/test_p10_13_capacity.py'),
    'cloud-recovery': ('tests/integrations/test_periodic_snapshot.py',
                       'tests/integrations/test_p18_lifecycle.py',
                       'tests/integrations/test_p18_bar_gap_recovery.py',
                       'tests/integrations/test_p18_history_contracts.py',
                       'tests/integrations/test_release_retention.py',
                       'tests/integrations/test_release_runtime_references.py', 'tools/release_retention.py',
                       'tests/integrations/test_alpaca_backup_evidence.py',
                       'tests/integrations/test_runtime_migration.py', 'tools/evidence/backup_runtime.py',
                       'requirements/execution-dual-linux-py313.lock.txt'),
    'arm64-recovery': ('tools/ci/disaster_recovery_portability.py',
                       'tests/integrations/test_disaster_recovery.py',
                       'tests/integrations/test_binance_disaster_recovery.py',
                       'tests/integrations/test_alpaca_disaster_recovery.py',
                       'tests/integrations/test_offsite_backup.py'),
    'grid-economics': tuple('tests/research/test_grid_batch_' + name + '.py'
                            for name in ('simulation', 'numeric_boundaries', 'inputs', 'dynamic', 'funding')),
    'colab-linux-locking': ('tests/research/acceptance_colab_linux.py',),
    'distribution': ('pyproject.toml', 'MANIFEST.in', 'setup.py'),
    'locking': ('src/factorlab/forward/_windows_lock.py',
                'src/factorlab/strategies/controller_lock.py',
                'tools/ci/lock_acceptance.py', 'tools/ci/windows_lock_probe.py'),
}
CAPABILITY_ENVIRONMENTS = {
    'cloud-software': (('3.13', 'ubuntu-24.04', 'x64'),),
    'cloud-systemd': (('3.13', 'ubuntu-24.04', 'x64'),),
    'cloud-lightweight': (('3.13', 'ubuntu-24.04', 'x64'), ('3.13', 'ubuntu-24.04', 'arm64')),
    'cloud-resources': (('3.13', 'ubuntu-24.04', 'x64'), ('3.13', 'ubuntu-24.04', 'arm64')),
    'cloud-recovery': (('3.13', 'ubuntu-24.04', 'x64'), ('3.13', 'ubuntu-24.04', 'arm64')),
    'arm64-recovery': (('3.13', 'ubuntu-24.04', 'x64'), ('3.13', 'ubuntu-24.04', 'arm64')),
    'grid-economics': (('3.14', 'windows-latest', 'x64'), ('3.14', 'ubuntu-24.04', 'x64')),
    'colab-linux-locking': (('3.13', 'ubuntu-24.04', 'x64'),),
    'distribution': (('3.14', 'windows-latest', 'x64'),),
    'locking': (('3.13', 'windows-latest', 'x64'), ('3.13', 'ubuntu-24.04', 'x64')),
}
SPECIAL_TESTS = {'tests/research/acceptance_colab_linux.py',
                 'tests/integrations/acceptance_runtime_capacity_linux.py'}
PUBLIC_CONTRACTS = ('src/factorlab/trading/', 'src/factorlab/strategies/protocol.py',
                    'src/factorlab/strategies/events.py', 'src/factorlab/strategies/package.py',
                    'src/factorlab/strategies/loader.py', 'src/factorlab/strategies/deployment.py',
                    'src/factorlab/integrations/disaster_recovery.py')


def valid_test_path(path):
    p = PurePosixPath(path)
    return (path == p.as_posix() and path.startswith('tests/') and
            p.name.startswith('test_') and p.suffix == '.py' and
            all(part not in ('', '.', '..') for part in path.split('/')) and
            not any(c in path for c in '\\:\r\n\x00*?[]'))


def canonical(path):
    p = PurePosixPath(path)
    return (path == p.as_posix() and not p.is_absolute() and '..' not in p.parts and
            not any(c in path for c in '\\:\r\n\x00') and
            not any(part.endswith((' ', '.')) for part in p.parts))


def classify(paths):
    result = dict.fromkeys(FLAGS, False)
    reasons = {flag: [] for flag in FLAGS}
    def require(path, rule, flags):
        for flag in flags:
            result[flag] = True
            reasons[flag].append(dict(path=path, rule=rule))
    for path in sorted(paths):
        p = PurePosixPath(path)
        if not canonical(path):
            require(path, 'noncanonical-path', FLAGS)
        elif (path.startswith(CONTROL_ROOTS) or path in CONTROL_FILES or
              p.name in ('conftest.py', 'sitecustomize.py', 'usercustomize.py')):
            require(path, 'control-or-discovery', FLAGS)
        elif (path.startswith('requirements/') or path in PACKAGE_FILES or
              path.startswith('src/factorlab/') and p.suffix in ('.cu', '.cpp', '.h', '.html', '.css', '.js')):
            require(path, 'dependencies-or-packaging', ('current', 'package'))
            if path in PACKAGE_FILES:
                require(path, 'entry-or-build-configuration', ('review',))
        elif (p.suffix in ('.py', '.json', '.csv', '.xml', '.yaml', '.yml', '.toml') or path.startswith(('docs/', 'configs/', 'examples/', 'deploy/', 'results/')) or
              p.suffix in DOC_SUFFIXES or path in ('LICENSE', 'NOTICE')):
            pass
        else:
            require(path, 'unclassified-input', ('current', 'locking'))
    return dict(result, reasons=reasons, files=sorted(paths))


def git(repository, *args):
    return subprocess.check_output(['git', *args], cwd=repository)


def tree(repository, revision):
    entries = {}
    for record in git(repository, 'ls-tree', '-r', '-z', revision).split(b'\0'):
        if record:
            meta, name = record.split(b'\t', 1)
            mode, kind, oid = meta.decode().split()
            entries[name.decode('utf-8')] = (mode, kind, oid)
    return entries


@dataclass
class AnalysisCache:
    """Process-local results populated exclusively from Git blobs read by this analyzer."""
    blobs: dict = field(default_factory=dict)
    syntax: dict = field(default_factory=dict)
    facts: dict = field(default_factory=dict)


def contents(repository, entries, cache=None):
    """Read unique text blobs in one Git process, without following worktree paths."""
    cache = cache if cache is not None else AnalysisCache()
    selected = {p: e for p, e in entries.items()
                if (not p.startswith('docs/') or p.endswith('.py')) and
                e[0] in ('100644', '100755') and
                (PurePosixPath(p).suffix in {'.py', '.toml', '.yaml', '.yml', '.json', '.ini', '.cfg',
                                            '.sh', '.bash', '.ps1', '.bat', '.cmd', '.js', '.ts'}
                 or PurePosixPath(p).name in ('MANIFEST.in', 'Makefile', 'Dockerfile'))}
    missing = sorted({e[2] for e in selected.values()} - cache.blobs.keys())
    if missing:
        data = subprocess.run(['git', 'cat-file', '--batch'], cwd=repository,
                              input=''.join(oid + '\n' for oid in missing).encode(),
                              stdout=subprocess.PIPE, check=True).stdout
        offset = 0
        for oid in missing:
            end = data.index(b'\n', offset)
            size = int(data[offset:end].split()[-1])
            offset = end + 1
            cache.blobs[oid] = data[offset:offset + size].decode('utf-8-sig')
            offset += size + 1
    return {p: cache.blobs[e[2]] for p, e in selected.items()}


def dotted(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return dotted(node.value) + '.' + node.attr
    return ''


class SourceFacts(ast.NodeVisitor):
    """Abstract string/path values flow to read/execute sinks, never to substring matches."""
    def __init__(self, path, parsed):
        self.path = path
        self.imports = set()
        self.references = set()
        self.dynamic = set()
        self.hooks = False
        self.env = {'__file__': {path}, '__name__': {self.module(path)}}
        self.aliases = {}
        self.functions = {n.name: n for n in parsed.body
                          if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        self.parameters = {name: [a.arg for a in (*node.args.posonlyargs, *node.args.args)]
                           for name, node in self.functions.items()}
        self.defaults = {}
        self.reexports = {}
        self.parameter_reads = set()
        self.calls = set()
        self.owner = None
        self.lazy_exports = {}
        self.lazy_arguments = set()
        if path.endswith('/__init__.py'):
            for statement in parsed.body:
                if (isinstance(statement, ast.Assign) and isinstance(statement.value, ast.Dict) and
                        any(isinstance(t, ast.Name) and t.id == '_EXPORTS' for t in statement.targets)):
                    self.lazy_exports = {k.value: v.value for k, v in zip(statement.value.keys, statement.value.values)
                                         if isinstance(k, ast.Constant) and isinstance(k.value, str) and
                                         isinstance(v, ast.Constant) and isinstance(v.value, str)}
        self.visit(parsed)
        self.reads_by_owner, self.calls_by_owner = {}, {}
        for owner, kind, value in self.parameter_reads:
            self.reads_by_owner.setdefault(owner, []).append((kind, value))
        for owner, callee, args, keywords in self.calls:
            self.calls_by_owner.setdefault(owner, []).append((callee, args, keywords))

    def visit_Module(self, node):
        declarations = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
        for statement in node.body:
            if not isinstance(statement, declarations):
                self.visit(statement)
        for statement in node.body:
            if isinstance(statement, declarations):
                self.visit(statement)

    @staticmethod
    def module(path):
        return path.removeprefix('src/').removesuffix('.py').replace('/', '.').removesuffix('.__init__')

    def call_name(self, node):
        name = dotted(node)
        root, _, rest = name.partition('.')
        return self.aliases.get(root, root) + ('.' + rest if rest else '')

    def values(self, node):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return {node.value}
        if isinstance(node, ast.Name):
            if node.id in self.env:
                return self.env[node.id]
            if node.id in self.aliases:
                return {'@symbol:' + self.aliases[node.id]}
            return set()
        if isinstance(node, ast.Attribute) and dotted(node).partition('.')[0] in self.aliases:
            return {'@symbol:' + self.call_name(node)}
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return set().union(*(self.values(v) for v in node.elts))
        if isinstance(node, ast.Dict):
            return set().union(*(self.values(v) for v in node.values))
        if isinstance(node, ast.JoinedStr):
            result = {''}
            for part in node.values:
                value = self.values(part.value) if isinstance(part, ast.FormattedValue) else self.values(part)
                result = {a + b for a in result for b in (value or {'*'})}
            return result
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Div, ast.Add)):
            left, right = self.values(node.left), self.values(node.right)
            if isinstance(node.op, ast.Div):
                return {str(PurePosixPath(a) / b) for a in left for b in right}
            return {a + b for a in left for b in (right or {'*'})}
        if isinstance(node, ast.Attribute) and node.attr == 'parent':
            return {str(PurePosixPath(v).parent) for v in self.values(node.value)}
        if isinstance(node, ast.Subscript):
            if (isinstance(node.value, ast.Attribute) and node.value.attr == 'parents' and
                    isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, int)):
                return {str(PurePosixPath(v).parents[node.slice.value])
                        for v in self.values(node.value.value)
                        if len(PurePosixPath(v).parents) > node.slice.value >= 0}
            return self.values(node.value)
        if isinstance(node, ast.IfExp):
            return self.values(node.body) | self.values(node.orelse)
        if isinstance(node, (ast.GeneratorExp, ast.ListComp, ast.SetComp)):
            return set().union(*(self.values(item.iter) for item in node.generators))
        if isinstance(node, ast.Attribute) and node.attr in ('body', 'value'):
            return self.values(node.value)
        if isinstance(node, ast.Call):
            qualified = self.call_name(node.func)
            name = qualified.split('.')[-1]
            if qualified in ('ast.parse', 'ast.fix_missing_locations', 'next') and node.args:
                return self.values(node.args[0])
            if qualified == 'ast.Module':
                return set().union(*(self.values(arg) for arg in node.args),
                                   *(self.values(item.value) for item in node.keywords if item.arg == 'body'))
            if qualified == 'inspect.getsource' and node.args:
                symbol = self.call_name(node.args[0])
                return {'@symbol:' + symbol} if symbol else set()
            if name in ('Path', 'PurePath', 'PurePosixPath', 'str', 'resolve', 'absolute', 'as_posix'):
                if node.args:
                    result = self.values(node.args[0])
                    for arg in node.args[1:]:
                        result = {str(PurePosixPath(a) / b) for a in result for b in self.values(arg)}
                    return result
                if isinstance(node.func, ast.Attribute):
                    return self.values(node.func.value)
            if name == 'get' and isinstance(node.func, ast.Attribute):
                return self.values(node.func.value) | (self.values(node.args[1]) if len(node.args) > 1 else set())
            if name in ('glob', 'rglob') and isinstance(node.func, ast.Attribute) and node.args:
                return {str(PurePosixPath(root) / ('**' if name == 'rglob' else '') / pattern)
                        for root in self.values(node.func.value) for pattern in self.values(node.args[0])}
            if name in ('sorted', 'iter', 'list', 'tuple') and node.args:
                return self.values(node.args[0])
            if name == 'compile' and node.args:
                return self.values(node.args[0])
            if name == 'joinpath' and isinstance(node.func, ast.Attribute):
                result = self.values(node.func.value)
                for argument in node.args:
                    result = {str(PurePosixPath(a) / b) for a in result for b in self.values(argument)}
                return result
            if name == 'with_name' and node.args and isinstance(node.func, ast.Attribute):
                return {str(PurePosixPath(v).with_name(n)) for v in self.values(node.func.value)
                        for n in self.values(node.args[0]) if '/' not in n}
            if name in ('read_text', 'read_bytes') and isinstance(node.func, ast.Attribute):
                # Values passed onward to compile/exec retain their input provenance.
                return self.values(node.func.value)
        return set()

    def reference(self, kind, node):
        for value in self.values(node):
            if '@parameter:' in value:
                self.parameter_reads.add((self.owner, kind, value))
            else:
                self.references.add((kind, value.removeprefix('./')))

    def visit_Import(self, node):
        for alias in node.names:
            self.imports.add(alias.name)
            self.aliases[alias.asname or alias.name.split('.')[0]] = alias.name if alias.asname else alias.name.split('.')[0]

    def visit_ImportFrom(self, node):
        package = self.module(self.path)
        if not self.path.endswith('/__init__.py'):
            package = package.rpartition('.')[0]
        prefix = '.'.join(package.split('.')[:len(package.split('.')) - node.level + 1]) if node.level else ''
        base = '.'.join(p for p in (prefix, node.module) if p)
        self.imports.add(base)
        for alias in node.names:
            self.imports.add(base + '.' + alias.name)
            self.aliases[alias.asname or alias.name] = base + '.' + alias.name
            if self.owner is None:
                self.reexports[self.module(self.path) + '.' + (alias.asname or alias.name)] = base + '.' + alias.name

    def visit_Attribute(self, node):
        name = dotted(node)
        root = name.partition('.')[0]
        if root in self.aliases:
            self.imports.add(self.call_name(node))
        self.generic_visit(node)

    def report_inventory(self, node):
        return (self.path in {
                    'src/factorlab/strategies/dual_ma_cli.py',
                    'src/factorlab/strategies/exploratory_real.py',
                    'src/factorlab/strategies/real_comparison.py'}
                and isinstance(node, ast.DictComp)
                and any(isinstance(item, ast.Call) and self.call_name(item.func).endswith('sha256')
                        for item in ast.walk(node.value))
                and any(isinstance(item, ast.Call) and isinstance(item.func, ast.Attribute)
                        and item.func.attr == 'rglob' and item.args
                        and isinstance(item.args[0], ast.Constant) and item.args[0].value == '*.py'
                        for generator in node.generators for item in ast.walk(generator.iter)))

    def visit_keyword(self, node):
        if node.arg == 'source_sha256' and self.report_inventory(node.value):
            return
        self.generic_visit(node)

    def visit_Assign(self, node):
        if (self.path == 'src/factorlab/strategies/dual_ma_cli.py'
                and any(isinstance(target, ast.Name) and target.id == 'code_hashes' for target in node.targets)
                and self.report_inventory(node.value)):
            return
        self.visit(node.value)
        value = self.values(node.value)
        for target in node.targets:
            if isinstance(target, ast.Name):
                self.env[target.id] = self.env.get(target.id, set()) | value
                alias = self.call_name(node.value)
                if (isinstance(node.value, ast.Call) and dotted(node.value.func) == 'getattr' and
                        len(node.value.args) >= 2):
                    roots = self.call_name(node.value.args[0])
                    members = self.values(node.value.args[1])
                    if len(members) == 1:
                        alias = roots + '.' + next(iter(members))
                if alias.split('.')[-1] in DYNAMIC_CALLS:
                    self.aliases[target.id] = alias
                if target.id == 'pytest_plugins':
                    self.hooks = True
                    self.imports.update(value)
            elif isinstance(target, (ast.Tuple, ast.List)):
                for item in target.elts:
                    if isinstance(item, ast.Name):
                        self.env[item.id] = self.env.get(item.id, set()) | value

    def visit_AnnAssign(self, node):
        if node.value is not None:
            self.visit_Assign(ast.Assign(targets=[node.target], value=node.value))

    def visit_For(self, node):
        if isinstance(node.target, ast.Name):
            self.env[node.target.id] = self.values(node.iter)
        self.generic_visit(node)

    def visit_DictComp(self, node):
        saved = self.env.copy()
        for generator in node.generators:
            self.visit(generator.iter)
            if isinstance(generator.target, ast.Name):
                self.env[generator.target.id] = self.values(generator.iter)
            for condition in generator.ifs:
                self.visit(condition)
        if isinstance(node, ast.DictComp):
            self.visit(node.key)
            self.visit(node.value)
        else:
            self.visit(node.elt)
        self.env = saved

    visit_ListComp = visit_DictComp
    visit_SetComp = visit_DictComp
    visit_GeneratorExp = visit_DictComp

    def visit_ClassDef(self, node):
        for expression in (*node.bases, *node.decorator_list):
            self.visit(expression)
        saved, saved_aliases, owner = self.env.copy(), self.aliases.copy(), self.owner
        self.owner = node.name
        for statement in node.body:
            self.visit(statement)
        self.env, self.aliases, self.owner = saved, saved_aliases, owner

    def visit_FunctionDef(self, node):
        previous_lazy = self.lazy_arguments
        self.lazy_arguments = set()
        if node.name == '__getattr__' and self.lazy_exports:
            for statement in node.body:
                if (isinstance(statement, ast.Assign) and isinstance(statement.value, ast.Call) and
                        dotted(statement.value.func) == '_EXPORTS.get'):
                    self.lazy_arguments.update(t.id for t in statement.targets if isinstance(t, ast.Name))
        if node.name.startswith('pytest_'):
            self.hooks = True
        for decorator in node.decorator_list:
            self.visit(decorator)
        positional = [*node.args.posonlyargs, *node.args.args]
        defaults = {arg.arg: self.values(value) for arg, value in
                    zip(positional[len(positional) - len(node.args.defaults):], node.args.defaults)}
        defaults.update({arg.arg: self.values(value) for arg, value in
                         zip(node.args.kwonlyargs, node.args.kw_defaults) if value is not None})
        self.defaults[node.name] = defaults
        saved, previous_owner = self.env.copy(), self.owner
        saved_aliases = self.aliases.copy()
        self.owner = node.name
        for arg in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs):
            self.env[arg.arg] = {'@parameter:' + arg.arg}
        for decorator in node.decorator_list:
            if (isinstance(decorator, ast.Call) and self.call_name(decorator.func) == 'pytest.mark.parametrize'
                    and len(decorator.args) >= 2 and isinstance(decorator.args[0], ast.Constant)
                    and isinstance(decorator.args[0].value, str)
                    and isinstance(decorator.args[1], (ast.List, ast.Tuple))):
                names = [name.strip() for name in decorator.args[0].value.split(',')]
                for row in decorator.args[1].elts:
                    values = row.elts if len(names) > 1 and isinstance(row, (ast.List, ast.Tuple)) else [row]
                    for name, value in zip(names, values):
                        self.env[name] |= self.values(value)
        for item in node.body:
            self.visit(item)
        self.env = saved
        self.owner = previous_owner
        self.aliases = saved_aliases
        self.lazy_arguments = previous_lazy

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Call(self, node):
        qualified = self.call_name(node.func)
        name = qualified.split('.')[-1]
        root = dotted(node.func).partition('.')[0]
        if root in self.aliases or isinstance(node.func, ast.Name) and node.func.id in self.functions:
            callable_name = self.module(self.path) + '.' + node.func.id if isinstance(node.func, ast.Name) and node.func.id in self.functions else qualified
            self.calls.add((self.owner, callable_name,
                            tuple(frozenset(self.values(arg)) for arg in node.args),
                            tuple((k.arg, frozenset(self.values(k.value))) for k in node.keywords if k.arg)))
        if name in READ_CALLS:
            receiver = node.func.value if isinstance(node.func, ast.Attribute) else None
            method_open = name == 'open' and bool(self.values(receiver))
            mode_index = 0 if method_open else 1
            mode = next((k.value for k in node.keywords if k.arg == 'mode'),
                        node.args[mode_index] if name == 'open' and len(node.args) > mode_index else None)
            modes = self.values(mode)
            reads = name != 'open' or not modes or any('r' in m or '+' in m for m in modes)
            if reads:
                if receiver is not None and name in ('read_text', 'read_bytes', 'open', 'exists', 'is_file', 'is_dir', 'glob', 'rglob', 'iterdir'):
                    self.reference('data', receiver)
                    if name in ('glob', 'rglob') and node.args:
                        for root in self.values(receiver):
                            for pattern in self.values(node.args[0]):
                                self.references.add(('data', str(PurePosixPath(root) / pattern)))
                if node.args and not method_open:
                    self.reference('data', node.args[0])
                if not node.args:
                    keys = {'open': ('file',), 'read_csv': ('filepath_or_buffer',),
                            'read_json': ('path_or_buf',), 'read_parquet': ('path',),
                            'read_excel': ('io',), 'read_pickle': ('filepath_or_buffer',),
                            'read_feather': ('path',), 'loadtxt': ('fname',), 'genfromtxt': ('fname',)}
                    for keyword in node.keywords:
                        if keyword.arg in keys.get(name, ()):
                            self.reference('data', keyword.value)
        if qualified in ('subprocess.run', 'subprocess.Popen', 'subprocess.check_call', 'subprocess.check_output', 'os.system') and node.args:
            for command in self.values(node.args[0]):
                for target in re.findall(r'(?:[\w.-]+/)+[\w.*?-]+\.py\b', command):
                    self.references.add(('code', target))
                for target in re.findall(r'\b(?:factorlab|tools)\.[\w.]+', command):
                    self.imports.add(target)
        dynamic = (qualified in ('builtins.exec', 'builtins.eval', 'exec', 'eval', '__import__', 'builtins.__import__') or
                   qualified.startswith(('importlib.', 'runpy.')) and name in DYNAMIC_CALLS)
        if (dynamic and name == 'import_module' and node.args and
                isinstance(node.args[0], ast.Name) and node.args[0].id in self.lazy_arguments):
            dynamic = False
        if dynamic:
            argument = node.args[1] if name in ('spec_from_file_location', 'SourceFileLoader') and len(node.args) > 1 else node.args[0] if node.args else None
            values = self.values(argument)
            if name in ('exec', 'eval') and values:
                self.reference('code', argument)
                for source in values:
                    if '@parameter:' in source:
                        continue
                    try:
                        embedded = ast.parse(source, filename=self.path)
                    except SyntaxError:
                        continue
                    self.visit(embedded)
            if name in ('import_module', '__import__', 'run_module'):
                for value in values:
                    if '@parameter:' in value:
                        self.parameter_reads.add((self.owner, 'module', value))
                    elif value.startswith('.'):
                        packages = self.values(node.args[1]) if len(node.args) > 1 else {self.module(self.path).rpartition('.')[0]}
                        self.imports.update(p + value for p in packages)
                    else:
                        self.imports.add(value)
            elif name not in ('exec', 'eval') or any('@parameter:' in value for value in values):
                self.reference('code', argument)
            elif isinstance(argument, ast.Call) and self.call_name(argument.func).endswith('compile') and argument.args:
                self.reference('code', argument.args[0])
            if not values or any('*' in v and '@parameter:' not in v for v in values):
                self.dynamic.add(name)
        self.generic_visit(node)


def configuration_references(path, text):
    """Only executable/config input declarations, not arbitrary serialized prose."""
    references = set()
    # Commands and declared source/input paths in tracked config and launch scripts.
    if PurePosixPath(path).suffix in ('.yml', '.yaml', '.toml', '.ini', '.cfg', '.json'):
        lines = [line.split('#', 1)[0] for line in text.splitlines()
                 if re.match(r'\s*(?:[\w.-]*[\s"\']*)?(?:run|entry|module|script|command|input|source|path|config|include|uses|pythonpath|testpaths)[\w.-]*["\']?\s*[:=]', line)]
    elif PurePosixPath(path).suffix in ('.sh', '.bash', '.ps1', '.bat', '.cmd') or PurePosixPath(path).name in ('Makefile', 'Dockerfile', 'MANIFEST.in'):
        lines = [line for line in text.splitlines() if not line.lstrip().startswith('#')]
    else:
        lines = []
    for line in lines:
        for value in re.findall(r'(?:[\w.-]+/)+[\w.*?/-]+', line):
            references.add(('config', value))
        for module in re.findall(r'\b(?:factorlab|tools)\.[\w.]+', line):
            references.add(('module', module))
    return references


class DependencyGraph(dict):
    def __init__(self):
        super().__init__()
        self.kinds = {}

    def edge(self, dependency, consumer, kind):
        if dependency != consumer:
            self.setdefault(dependency, set()).add(consumer)
            self.kinds.setdefault((dependency, consumer), set()).add(kind)


def graph(texts, names, cache=None, entries=None):
    cache = cache if cache is not None else AnalysisCache()
    names = set(names)
    modules = {}
    for path in texts:
        if path.endswith('.py'):
            modules.setdefault(SourceFacts.module(path), set()).add(path)
            # Script-directory imports resolve locally; tools/data also has legacy root aliases.
            if path.startswith('tools/data/'):
                modules.setdefault(PurePosixPath(path).stem, set()).add(path)
    consumers, uncertain = DependencyGraph(), {}
    matches = {}
    def symbol_values(value, seen=frozenset()):
        if not value.startswith('@symbol:') or value in seen:
            return {value}
        token = re.match(r'@symbol:[\w.]+', value).group()
        symbol = token.removeprefix('@symbol:')
        module, _, member = symbol.rpartition('.')
        resolved = set()
        for source in modules.get(module, ()):
            facts = cache.facts[(source, entries[source][2] if entries else texts[source])]
            resolved.update(facts.env.get(member, ()))
        return set().union(*(symbol_values(value.replace(token, item), seen | {value})
                             for item in resolved)) if resolved else {value}
    def reference(value, path, kind):
        if value.startswith('@symbol:'):
            symbol = value.removeprefix('@symbol:')
            for length in range(len(symbol.split('.')), 0, -1):
                for dependency in modules.get('.'.join(symbol.split('.')[:length]), ()):
                    consumers.edge(dependency, path, kind)
            for resolved in symbol_values(value):
                if resolved != value:
                    reference(resolved, path, kind)
            return
        key = (value, str(PurePosixPath(path).parent))
        if key not in matches:
            candidates = {value, str(PurePosixPath(path).parent / value)}
            found = candidates & names
            if any(c in value for c in '*?[') and '/' in value and not value.startswith(('*', '?')):
                found |= {p for p in names if any(fnmatch.fnmatchcase(p, candidate) for candidate in candidates)}
            matches[key] = found
        for dependency in matches[key]:
            consumers.edge(dependency, path, kind)
    for path, text in texts.items():
        if path.endswith('.py'):
            oid = entries[path][2] if entries else text
            key = (path, oid)
            if key not in cache.facts:
                if oid not in cache.syntax:
                    cache.syntax[oid] = ast.parse(text, filename=path)
                cache.facts[key] = SourceFacts(path, cache.syntax[oid])
    functions, reexports = {}, {}
    for path, text in texts.items():
        if path.endswith('.py'):
            facts = cache.facts[(path, entries[path][2] if entries else text)]
            reexports.update(facts.reexports)
            for name in facts.parameters:
                functions[SourceFacts.module(path) + '.' + name] = (path, facts, name)
    def substitute(values, bindings):
        resolved = set()
        for value in values:
            variants = {value}
            for parameter in set(re.findall(r'@parameter:([A-Za-z_]\w*)', value)):
                variants = {variant.replace('@parameter:' + parameter, bound)
                            for variant in variants for bound in bindings.get(parameter, {'*'})}
            resolved.update(variants)
        return resolved
    def route(callable_name, args, keywords, consumer, visited=frozenset()):
        aliases_seen = set()
        while callable_name not in functions and callable_name not in aliases_seen:
            aliases_seen.add(callable_name)
            if callable_name in reexports:
                callable_name = reexports[callable_name]
            elif callable_name in exports:
                callable_name = exports[callable_name] + '.' + callable_name.rpartition('.')[2]
            else:
                return
        if callable_name not in productive or callable_name in visited:
            return
        _, facts, name = functions[callable_name]
        bindings = dict(facts.defaults.get(name, {}))
        bindings.update(zip(facts.parameters[name], (values or {'*'} for values in args)))
        bindings.update({key: values or {'*'} for key, values in keywords})
        for kind, value in facts.reads_by_owner.get(name, ()):
            for resolved in substitute([value], bindings):
                if '@parameter:' not in resolved:
                    if kind == 'module':
                        sources = modules.get(resolved, ())
                        if any(c in resolved for c in '*?['):
                            sources = {p for module, paths in modules.items()
                                       if fnmatch.fnmatchcase(module, resolved) for p in paths}
                        for dependency in sources:
                            consumers.edge(dependency, consumer, 'code')
                    else:
                        reference(resolved, consumer, kind)
        for callee, positional, named in facts.calls_by_owner.get(name, ()):
            if canonical(callee) in productive:
                route(callee, [substitute(values, bindings) for values in positional],
                      [(key, substitute(values, bindings)) for key, values in named],
                      consumer, visited | {callable_name})
    exports = {}
    for path, text in texts.items():
        if path.endswith('/__init__.py'):
            facts = cache.facts[(path, entries[path][2] if entries else text)]
            for name, module in facts.lazy_exports.items():
                package = SourceFacts.module(path)
                exports[package + '.' + name] = package + module if module.startswith('.') else module
    def canonical(callable_name):
        seen = set()
        while callable_name not in functions and callable_name not in seen:
            seen.add(callable_name)
            if callable_name in reexports:
                callable_name = reexports[callable_name]
            elif callable_name in exports:
                callable_name = exports[callable_name] + '.' + callable_name.rpartition('.')[2]
            else:
                break
        return callable_name
    productive, callers = set(), {}
    for callable_name, (_, facts, name) in functions.items():
        if name in facts.reads_by_owner:
            productive.add(callable_name)
        for callee, _, _ in facts.calls_by_owner.get(name, ()):
            callers.setdefault(canonical(callee), set()).add(callable_name)
    productive = closure(productive, callers)
    for path, text in texts.items():
        if not path.endswith('.py'):
            for kind, value in configuration_references(path, text):
                if kind == 'module':
                    for dependency in modules.get(value, ()):
                        consumers.edge(dependency, path, 'config')
                else:
                    reference(value, path, kind)
            continue
        oid = entries[path][2] if entries else text
        key = (path, oid)
        facts = cache.facts[key]
        resolved_imports = facts.imports | {exports[module] for module in facts.imports if module in exports}
        for module in facts.imports:
            if module.endswith('.*'):
                resolved_imports.update(value for name, value in exports.items()
                                        if name.rpartition('.')[0] == module[:-2])
        for module in resolved_imports:
            parts = module.split('.')
            for length in range(1, len(parts) + 1):
                name = '.'.join(parts[:length])
                sources = modules.get(name, ())
                if '*' in name:
                    sources = set().union(*(v for k, v in modules.items() if fnmatch.fnmatchcase(k, name)))
                if length == 1 and '.' not in module:
                    sources = set(sources) | (names & {str(PurePosixPath(path).parent / (module + '.py'))})
                for source in sources:
                    consumers.edge(source, path, 'test' if path.startswith('tests/') else 'code')
        for kind, value in facts.references:
            reference(value, path, kind)
        for _, callee, args, keywords in facts.calls:
            route(callee, args, keywords, path)
        if facts.dynamic or facts.hooks:
            uncertain[path] = sorted(facts.dynamic | ({'test-control-hook'} if facts.hooks else set()))
        if facts.dynamic and path in DYNAMIC_SCOPES:
            for provider in texts:
                if provider.endswith('.py') and provider.startswith(DYNAMIC_SCOPES[path]):
                    consumers.edge(provider, path, 'dynamic')
    # Pytest fixture discovery and configuration are scoped by directory, not reverse imports.
    for path in names:
        if PurePosixPath(path).name == 'conftest.py':
            root = str(PurePosixPath(path).parent)
            for target in texts:
                if valid_test_path(target) and (root == '.' or target.startswith(root + '/')):
                    consumers.edge(path, target, 'test')
    return consumers, uncertain


def closure(paths, consumers):
    affected, pending = set(paths), list(paths)
    while pending:
        for consumer in consumers.get(pending.pop(), ()):
            if consumer not in affected:
                affected.add(consumer)
                pending.append(consumer)
    return affected


def affected_consumers(repository, paths):
    texts = {p.relative_to(repository).as_posix(): p.read_text(encoding='utf-8-sig')
             for p in (repository / 'src/factorlab').rglob('*.py')}
    consumers, _ = graph(texts, texts)
    return sorted(closure(paths, consumers))


def domain(path):
    parts = PurePosixPath(path).parts
    if path.startswith('src/factorlab/'):
        if len(parts) > 3 and parts[2] == 'integrations':
            return '/'.join(parts[:4]) + '/'
        if len(parts) > 3:
            return '/'.join(parts[:-1]) + '/'
    if path.startswith(('tools/', 'examples/', 'configs/', 'deploy/')) and len(parts) > 2:
        return '/'.join(parts[:2]) + '/'
    return None


def changed_test_nodes(path, old_text, new_text):
    """Narrow only a test-body/decorator edit with identical module/class/fixture machinery."""
    before, after = ast.parse(old_text), ast.parse(new_text)
    def partition(parsed):
        tests, rest = {}, []
        for node in parsed.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith('test_'):
                tests[node.name] = ast.dump(node, include_attributes=False)
            else:
                rest.append(ast.dump(node, include_attributes=False))
        return tests, rest
    old, old_rest = partition(before)
    new, new_rest = partition(after)
    if old_rest != new_rest or old.keys() != new.keys():
        return [path]
    changed = {name for name in new if new[name] != old[name]}
    functions = {node.name: node for node in after.body
                 if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in new}
    if any(isinstance(node, (ast.Global, ast.Nonlocal))
           for name in changed for node in ast.walk(functions[name])):
        return [path]
    rest = [node for node in after.body if node not in functions.values()]
    if any(isinstance(node, ast.Name) and node.id in changed
           for statement in rest for node in ast.walk(statement)):
        return [path]
    users = {}
    for name, function in functions.items():
        for node in ast.walk(function):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in functions:
                users.setdefault(node.id, set()).add(name)
    return [path + '::' + name for name in sorted(closure(changed, users))] or [path]


def environment_selection(scope, selected, affected, paths, entries, package, before=()):
    capabilities, reasons = [], []
    for capability, roots in CAPABILITY_ENTRIES.items():
        hits = sorted(p for p in affected if p in roots or any(root.endswith('/') and p.startswith(root) for root in roots))
        if capability == 'distribution' and package and not hits:
            hits = sorted(paths)
        if hits:
            capabilities.append(capability)
            reasons.extend(dict(capability=capability, path=p, rule='affected-runtime-entry') for p in hits)
    rows = {}
    def add(version, os, arch, targets=(), capability=None, row_scope='targeted'):
        row = rows.setdefault((version, os, arch), dict(python=version, os=os, arch=arch,
                               scope=row_scope, targets=set(), capabilities=set()))
        if row_scope == 'full':
            row['scope'] = 'full'
        row['targets'].update(targets)
        if capability:
            row['capabilities'].add(capability)
    if selected or scope == 'full':
        add('3.13', 'windows-latest', 'x64', selected, row_scope=scope)
        if scope == 'full' or any(p.startswith(PUBLIC_CONTRACTS) for p in paths):
            add('3.14', 'windows-latest', 'x64', selected, row_scope=scope)
    if scope == 'full':
        required = sorted(node for node in POSIX_NODES
                          if node.split('::')[0] in before or node.split('::')[0] in entries)
        if required:
            add('3.13', 'ubuntu-24.04', 'x64', required)
    for capability in capabilities:
        files = [p for p in CAPABILITY_ENTRIES[capability] if
                 (valid_test_path(p) or p in SPECIAL_TESTS) and p in affected and p in entries]
        targets = [target for p in files for target in
                   ([t for t in selected if t.split('::')[0] == p] or [p])]
        windows_required = _platform_contract.platform_scope(targets, WINDOWS_NODES)
        if windows_required:
            covered = _platform_contract.platform_scope(selected, WINDOWS_NODES)
            add('3.13', 'windows-latest', 'x64', windows_required - covered, capability)
        for version, os, arch in CAPABILITY_ENVIRONMENTS[capability]:
            add(version, os, arch, targets, capability)
    matrix = [dict(row, targets=sorted(row['targets']), capabilities=sorted(row['capabilities']))
              for _, row in sorted(rows.items())]
    all_targets = sorted(set(selected).union(*(set(row['targets']) for row in matrix)))
    return dict(scope='targeted' if scope == 'none' and capabilities else scope,
                targets=all_targets, matrix=matrix, capabilities=capabilities,
                capability_reasons=reasons)


def select(repository, base, head, cache=None):
    cache = cache if cache is not None else AnalysisCache()
    base = git(repository, 'merge-base', base, head).decode().strip()
    head = git(repository, 'rev-parse', head + '^{commit}').decode().strip()
    before, after = tree(repository, base), tree(repository, head)
    paths = sorted(p for p in before.keys() | after.keys() if before.get(p) != after.get(p))
    texts = [contents(repository, entries, cache) for entries in (before, after)]
    graphs = [graph(text, entries, cache, entries) for text, entries in zip(texts, (before, after))]
    # Union before traversal: a removed edge followed by a new edge must not truncate propagation.
    consumers = DependencyGraph()
    uncertain = {}
    for edges, unknown in graphs:
        for dependency, users in edges.items():
            for user in users:
                for kind in edges.kinds[(dependency, user)]:
                    consumers.edge(dependency, user, kind)
        for loader, kinds in unknown.items():
            uncertain.setdefault(loader, set()).update(kinds)
    impacted = {path: closure([path], consumers) for path in paths}
    affected = set().union(set(paths), *impacted.values())
    result = classify(paths)
    seen = {flag: {(r['path'], r['rule']) for r in result['reasons'][flag]} for flag in FLAGS}
    def require(path, rule, flags=('current', 'locking')):
        for flag in flags:
            result[flag] = True
            if (path, rule) not in seen[flag]:
                seen[flag].add((path, rule))
                result['reasons'][flag].append(dict(path=path, rule=rule))
    targets = {p for p in affected if valid_test_path(p) and p in after and after[p][0] in ('100644', '100755')}
    expansions = []
    code_changes = {p for p in paths if p.endswith('.py') and not p.startswith(('tests/', 'docs/'))}
    for loader, kinds in uncertain.items():
        if 'test-control-hook' in kinds and loader in paths:
            require(loader, 'test-control-hook', FLAGS)
        if kinds - {'test-control-hook'} and loader in affected:
            users = closure([loader], consumers)
            tests = {p for p in users if (valid_test_path(p) or p in SPECIAL_TESTS) and p in after}
            if tests:
                expansions.append(dict(path=loader, rule='dynamic-consumer-coverage', scope=sorted(tests)))
    for path in paths:
        old, new = before.get(path), after.get(path)
        if (new and new[0] not in ('100644', '100755')) or (old and old[0] not in ('100644', '100755')):
            require(path, 'nonregular-mode')
        if path in code_changes and not any((valid_test_path(p) or p in SPECIAL_TESTS) and p in after for p in impacted[path]):
            root = domain(path)
            if root:
                sources = {p for p in before.keys() | after.keys() if p.startswith(root) and p.endswith('.py')}
                users = closure(sources, consumers)
                tests = {p for p in users if valid_test_path(p) and p in after}
                if tests:
                    targets.update(tests)
                    affected.update(users)
                    expansions.append(dict(path=path, rule='module-contract-coverage', scope=[root]))
                else:
                    require(path, 'no-proven-module-coverage')
            else:
                dependencies = {dependency for dependency, users in consumers.items()
                                if path in users and dependency.startswith('src/factorlab/')
                                and consumers.kinds[(dependency, path)] & {'code'}}
                users = closure(dependencies, consumers)
                tests = {p for p in users if valid_test_path(p) and p in after}
                if tests:
                    targets.update(tests)
                    affected.update(users)
                    expansions.append(dict(path=path, rule='imported-contract-coverage',
                                           scope=sorted(dependencies)))
                else:
                    require(path, 'unclassified-code-scope')
    for path in affected:
        if path in CAPABILITY_ENTRIES['locking']:
            require(path, 'affected-lock-contract', ('locking',))
    selected = []
    for target in sorted(targets):
        # Narrow changed tests only when no production/input change also reaches the file.
        if (target in paths and target in before and target in after and
                all(target not in impacted[p] for p in paths if p != target)):
            selected.extend(changed_test_nodes(target, texts[0][target], texts[1][target]))
        else:
            selected.append(target)
    rules_by_path = {}
    for reasons in result['reasons'].values():
        for reason in reasons:
            rules_by_path.setdefault(reason['path'], set()).add(reason['rule'])
    decisions = [dict(path=path, before=before.get(path), after=after.get(path),
                      consumers=sorted(impacted[path] - {path}),
                      tests=sorted(impacted[path] & targets),
                      rules=sorted(rules_by_path.get(path, ())) or ['runtime-consumers-only'])
                 for path in paths]
    scope = 'full' if result['current'] else 'targeted' if targets else 'none'
    result.update(schema='FACTORLAB_PR_RISK_V2', base=base, head=head,
                  affected=sorted(affected), targeted_tests=sorted(targets), decisions=decisions,
                  selection=dict(environment_selection(scope, selected, affected, paths, after, result['package'], before),
                                 expansions=expansions),
                  dependencies=[dict(source=source, consumer=user, kinds=sorted(kinds))
                                for (source, user), kinds in sorted(consumers.kinds.items())
                                if source in affected and user in affected])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repository', type=Path, required=True)
    parser.add_argument('--base', required=True)
    parser.add_argument('--head', required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--github-output', type=Path)
    args = parser.parse_args()
    result = select(args.repository, args.base, args.head)
    args.output.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    if args.github_output:
        with args.github_output.open('a', encoding='utf-8') as stream:
            for key in FLAGS:
                stream.write(f'{key}={str(result[key]).lower()}\n')
    print(json.dumps(result))


if __name__ == '__main__':
    main()
