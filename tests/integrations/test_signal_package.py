"""Synthetic private closures obey the shared release and worker contracts."""
from decimal import Decimal
import json
from pathlib import Path
import importlib
import sys
from types import ModuleType
import zipfile

import pytest

from factorlab.strategies.package import install_package, load_package_sources
from factorlab.strategies.protocol import StrategySpecV2
from factorlab.strategies.signal_package import _source_closure, build_signal_package, build_signal_plan
from factorlab.strategies.worker import _load_strategy_module


@pytest.fixture
def runtime(monkeypatch):
    # Isolate packaging from signal evaluation while exercising the real V2 manifest.
    module = ModuleType('factorlab.strategies.signal_runtime')

    class ResearchSignalStrategy:
        def __init__(self, *, account_id, capital, configuration, signal_module,
                     signal_function='calculate_signal'):
            self.account_id = account_id
            self.capital = capital
            self.configuration = configuration
            self.signal_module = signal_module
            self.signal_function = signal_function

        def decide(self, event, state):
            signal = getattr(importlib.import_module(self.signal_module), self.signal_function)
            return signal(event, state)

        def describe(self):
            return StrategySpecV2(
                strategy_id=self.configuration['strategy_id'],
                version=self.configuration['version'], market='ALPACA_US_EQUITY',
                account_id=self.account_id, symbols=self.configuration['trade_symbols'],
                decision_kind='target_weights',
                data=dict(data_types=['closed_bar'], history_limit=self.configuration['history_limit'],
                          historical_observations=False),
                schedule=dict(kind='interval', interval_seconds=86400),
                state=dict(version='1', migration='reset', from_versions=[]),
                capital=dict(currency='USD', requested=Decimal(self.capital)),
                execution=self.configuration['execution'])

    module.ResearchSignalStrategy = ResearchSignalStrategy
    monkeypatch.setitem(sys.modules, module.__name__, module)
    return module


@pytest.fixture
def inputs(tmp_path):
    private = tmp_path / 'private'
    private.mkdir()
    (private / 'entry.py').write_text(
        'raise RuntimeError("private source imported during discovery")\n', encoding='utf-8')
    (private / 'helper.py').write_text('VALUE = 7\n', encoding='utf-8')
    (private / 'unselected.py').write_text('SECRET = "not packaged"\n', encoding='utf-8')
    (private / 'research.csv').write_text('not packaged\n', encoding='utf-8')
    return dict(private_source=private, source_files=['entry.py', 'helper.py'],
                signal_module='entry', account_id='paper', capital='1000.25',
                code_commit='a' * 40, destination=tmp_path / 'release.zip',
                evidence={'synthetic': True},
                configuration=dict(strategy_id='synthetic-signal', version='1', branch='fixture',
                    input_columns=['AAPL'], trade_symbols=['AAPL'], symbol_mapping={'AAPL': 'AAPL'},
                    history_limit=10,
                    execution=dict(order_types=['LIMIT'], time_in_force=['DAY'], shorting=False,
                                   fractional_quantities=False, reduce_only=False)))


def test_declared_model_must_belong_to_selected_source_closure(inputs, runtime):
    model = dict(kind='qlib_v100_monthly_ridge', schema_version=1,
                 file='private_signal/model_artifact.py', artifact_sha256='a' * 64,
                 covered_start='2026-01-02', covered_end='2026-12-01')
    with pytest.raises(ValueError, match='invalid model_artifact metadata fields'):
        build_signal_package(**inputs, model_artifact=model)
    assert not inputs['destination'].exists()


def test_allowlist_release_and_discovery_do_not_execute_private_source(tmp_path, inputs, runtime, monkeypatch):
    manifest = build_signal_package(**inputs)
    with zipfile.ZipFile(inputs['destination']) as archive:
        assert set(archive.namelist()) == {
            'manifest.json', 'strategy.py', 'private_signal/__init__.py',
            'private_signal/entry.py', 'private_signal/helper.py'}
    release, installed = install_package(inputs['destination'], tmp_path / 'releases')
    verified, sources = load_package_sources(release)
    assert verified == installed == manifest
    assert sources['private_signal/helper.py'] == 'VALUE = 7\n'
    monkeypatch.setitem(sys.modules, 'factorlab_selected_strategy', ModuleType('placeholder'))
    entry = _load_strategy_module(release, dict(file='strategy.py', package=True))
    strategy = entry.Strategy(**manifest['configuration'])
    assert strategy.describe().strategy_id == 'synthetic-signal'
    assert strategy.signal_module == 'factorlab_selected_strategy.private_signal.entry'
    assert strategy.signal_function == 'calculate_signal'
    assert manifest['requirements']['capital']['requested'] == '1000.25'
    assert manifest['requirements']['execution'] == inputs['configuration']['execution']
    with pytest.raises(RuntimeError, match='private source imported'):
        importlib.import_module(strategy.signal_module)
    sys.modules.pop('factorlab_selected_strategy.private_signal', None)


def test_nested_release_creates_each_directory_with_private_mode(tmp_path, inputs, runtime, monkeypatch):
    from pathlib import Path

    root = inputs['private_source']
    (root / 'nested').mkdir()
    (root / 'nested' / '__init__.py').write_bytes(b'')
    (root / 'nested' / 'entry.py').write_text('VALUE = 1\n', encoding='utf-8')
    build_signal_package(**dict(inputs, source_files=['nested/__init__.py', 'nested/entry.py'],
                               signal_module='nested.entry'))
    mkdir = Path.mkdir
    calls = []

    def record(path, mode=0o777, parents=False, exist_ok=False):
        calls.append((path, mode, parents))
        return mkdir(path, mode=mode, parents=parents, exist_ok=exist_ok)

    monkeypatch.setattr(Path, 'mkdir', record)
    install_package(inputs['destination'], tmp_path / 'releases')
    payload_directories = [(path.name, mode, parents) for path, mode, parents in calls
                           if '.staging-' in str(path)]
    assert ('private_signal', 0o700, False) in payload_directories
    assert ('nested', 0o700, False) in payload_directories
    assert all(mode == 0o700 and not parents for _, mode, parents in payload_directories)


def test_build_plan_resolves_release_paths_and_preserves_version_configs(tmp_path, inputs, runtime):
    releases = []
    for version in ('one', 'two'):
        release = dict(inputs, private_source='private', destination=version + '.zip',
                       configuration=dict(inputs['configuration'], version=version))
        releases.append(release)
    plan = tmp_path / 'build.json'
    plan.write_text(json.dumps(releases), encoding='utf-8')
    results = build_signal_plan(plan)
    assert [Path(result['destination']).name for result in results] == ['one.zip', 'two.zip']
    assert results[0]['package_id'] != results[1]['package_id']
    for version in ('one', 'two'):
        with zipfile.ZipFile(tmp_path / (version + '.zip')) as archive:
            manifest = json.loads(archive.read('manifest.json'))
        assert manifest['strategy_version'] == version


def test_explicit_callable_and_reproducible_archive(tmp_path, inputs, runtime):
    first = build_signal_package(**dict(inputs, signal_function='custom_signal'))
    other = tmp_path / 'other.zip'
    second = build_signal_package(**dict(inputs, destination=other, signal_function='custom_signal'))
    assert first == second
    assert inputs['destination'].read_bytes() == other.read_bytes()
    assert first['configuration']['signal_function'] == 'custom_signal'


@pytest.mark.parametrize('names,module', [
    ([], 'entry'), (['helper.py'], 'entry'),
    (['entry.py', 'entry.py'], 'entry'), (['entry.py', 'ENTRY.py'], 'entry'),
    (['entry.py', '../outside.py'], 'entry'), (['entry.py', '/outside.py'], 'entry'),
    (['entry.py', 'C:/outside.py'], 'entry'), (['entry.py', 'nested\\outside.py'], 'entry'),
    (['entry.py', 'research.csv'], 'entry'), (['entry.py'], '../entry'),
])
def test_rejects_invalid_source_allowlists(inputs, names, module):
    with pytest.raises(ValueError):
        _source_closure(inputs['private_source'], names, module)


def test_nested_explicit_closure(inputs):
    root = inputs['private_source']
    (root / 'nested').mkdir()
    (root / 'nested' / '__init__.py').write_bytes(b'')
    (root / 'nested' / 'entry.py').write_text('from .helper import VALUE\n', encoding='utf-8')
    (root / 'nested' / 'helper.py').write_text('VALUE = 1\n', encoding='utf-8')
    names = ['nested/__init__.py', 'nested/entry.py', 'nested/helper.py']
    closure = _source_closure(root, names, 'nested.entry')
    assert set(closure) == {'private_signal/' + name for name in names} | {'private_signal/__init__.py'}


def test_file_relative_json_and_license_survive_worker_sources(tmp_path, inputs, runtime, monkeypatch):
    private = inputs['private_source']
    (private / 'entry.py').write_text(
        'import json\nfrom pathlib import Path\n'
        'def calculate_signal(event, state):\n'
        '    return json.loads(Path(__file__).with_name("settings.json").read_text(encoding="utf-8"))\n',
        encoding='utf-8')
    (private / 'settings.json').write_text('{"weight": 0.25, "label": "synthetic"}\n', encoding='utf-8')
    (private / 'LICENSE-DEPENDENCY').write_text('Synthetic license\n', encoding='utf-8')
    (private / 'NOTICE').write_text('Synthetic notice\n', encoding='utf-8')
    names = ['entry.py', 'settings.json', 'LICENSE-DEPENDENCY', 'NOTICE']
    manifest = build_signal_package(**dict(inputs, source_files=names))
    release, _ = install_package(inputs['destination'], tmp_path / 'releases')
    _, sources = load_package_sources(release)
    worker_root = tmp_path / 'worker'
    for name, source in sources.items():
        destination = worker_root / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(source, encoding='utf-8')
    assert (worker_root / 'private_signal/LICENSE-DEPENDENCY').read_text() == 'Synthetic license\n'
    assert (worker_root / 'private_signal/NOTICE').read_text() == 'Synthetic notice\n'
    for name in ('factorlab_selected_strategy', 'factorlab_selected_strategy.private_signal',
                 'factorlab_selected_strategy.private_signal.entry'):
        monkeypatch.delitem(sys.modules, name, raising=False)
    module = _load_strategy_module(worker_root, dict(file='strategy.py', package=True))
    strategy = module.Strategy(**manifest['configuration'])
    assert strategy.decide({}, {}) == {'weight': 0.25, 'label': 'synthetic'}
    for name in ('factorlab_selected_strategy.private_signal.entry',
                 'factorlab_selected_strategy.private_signal', 'factorlab_selected_strategy'):
        sys.modules.pop(name, None)


def test_non_utf8_resource_rejected(inputs, runtime):
    (inputs['private_source'] / 'settings.json').write_bytes(b'\xff')
    with pytest.raises(UnicodeDecodeError):
        build_signal_package(**dict(inputs, source_files=['entry.py', 'settings.json']))


def test_rejects_invalid_callable(inputs, runtime):
    with pytest.raises(ValueError, match='signal_function'):
        build_signal_package(**dict(inputs, signal_function='module.function'))




