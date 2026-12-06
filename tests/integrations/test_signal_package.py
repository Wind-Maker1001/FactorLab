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


def _make_monthly_ridge_artifact(month, *, slope, commit):
    import pandas as pd
    from factorlab.strategies.qlib_blend_ridge import (
        ARTIFACT_KIND, FEATURE_NAMES, LABEL_MATURITY_SESSIONS, MIN_TRAIN_DAYS,
        RIDGE_ALPHA, SCHEMA_VERSION, TRAIN_LOOKBACK_SESSIONS,
        canonical_artifact_digest, validate_ridge_artifact,
    )
    from factorlab.strategies.v179_v182_native import TICKERS

    eff = pd.Timestamp(month + '-01')
    cutoff = eff - pd.Timedelta(days=7)
    start = eff - pd.Timedelta(days=760)
    artifact = dict(
        schema_version=SCHEMA_VERSION,
        kind=ARTIFACT_KIND,
        alpha=RIDGE_ALPHA,
        min_train_days=MIN_TRAIN_DAYS,
        train_lookback_sessions=TRAIN_LOOKBACK_SESSIONS,
        label_maturity_sessions=LABEL_MATURITY_SESSIONS,
        feature_names=list(FEATURE_NAMES),
        eligible_symbols=list(TICKERS),
        omit_sndk=False,
        covered_start=str(start.date()),
        covered_end=month + '-04',
        covered_months=[month],
        insufficient_months=[],
        models={month: dict(
            month=month,
            effective_from_signal_date=str(eff.date()),
            label_maturity_date=str(eff.date()),
            train_start=str(start.date()),
            train_cutoff=str(cutoff.date()),
            train_days=504,
            train_rows=4000,
            scaler_mean=[0.0] * len(FEATURE_NAMES),
            scaler_scale=[1.0] * len(FEATURE_NAMES),
            ridge_coef=[float(slope)] + [0.0] * (len(FEATURE_NAMES) - 1),
            ridge_intercept=0.25,
        )},
        provenance=dict(source_identity='alpaca-iex', target_month=month, code_commit=commit),
    )
    artifact['artifact_sha256'] = canonical_artifact_digest(artifact)
    return validate_ridge_artifact(artifact)


@pytest.mark.parametrize('declare_fitted_months', [True, False])
def test_signal_model_refresh_syncs_optional_fitted_months_and_preserves_history(
    tmp_path, inputs, runtime, monkeypatch, declare_fitted_months,
):
    from copy import deepcopy
    from factorlab.strategies.package import (
        verify_artifact_refresh_packages, verify_packaged_model_artifact,
    )
    from factorlab.strategies.qlib_blend_ridge import (
        append_monthly_ridge_artifact, dump_artifact_python_module,
    )
    from factorlab.strategies.signal_package import build_signal_model_refresh

    # Artifact refresh requires preserve state migration on the V2 strategy spec.
    orig_describe = runtime.ResearchSignalStrategy.describe

    def preserve_describe(self):
        spec = orig_describe(self)
        return StrategySpecV2(
            strategy_id=spec.strategy_id, version=spec.version, market=spec.market,
            account_id=spec.account_id, symbols=spec.symbols, decision_kind=spec.decision_kind,
            data=spec.data, schedule=spec.schedule,
            state=dict(version='1', migration='preserve', from_versions=[]),
            capital=spec.capital, execution=spec.execution,
        )

    monkeypatch.setattr(runtime.ResearchSignalStrategy, 'describe', preserve_describe)

    commit = 'a' * 40
    art_nov = _make_monthly_ridge_artifact('2026-11', slope=1.25, commit=commit)
    private = inputs['private_source']
    (private / 'model_artifact.py').write_text(
        dump_artifact_python_module(art_nov), encoding='utf-8')
    metadata = dict(
        file='private_signal/model_artifact.py',
        kind=art_nov['kind'],
        schema_version=art_nov['schema_version'],
        artifact_sha256=art_nov['artifact_sha256'],
        covered_start=art_nov['covered_start'],
        covered_end=art_nov['covered_end'],
        omit_sndk=art_nov['omit_sndk'],
    )
    if declare_fitted_months:
        metadata['fitted_months'] = len(art_nov['models'])

    releases = tmp_path / 'releases'
    base_archive = tmp_path / 'base.zip'
    build_signal_package(
        **dict(inputs, source_files=['entry.py', 'helper.py', 'model_artifact.py'],
               destination=base_archive,
               evidence=dict(synthetic=True, model_artifact_sha256=art_nov['artifact_sha256']),
               model_artifact=metadata),
    )
    cur_release, cur_manifest = install_package(base_archive, releases)
    _, cur_sources = load_package_sources(cur_release)
    cur_artifact = verify_packaged_model_artifact(cur_manifest, cur_sources)
    assert ('fitted_months' in cur_manifest['model_artifact']) is declare_fitted_months
    if declare_fitted_months:
        assert cur_manifest['model_artifact']['fitted_months'] == 1

    # Append two consecutive months and verify fitted_months + historical parameter preservation.
    for expected_count, (month, slope) in enumerate([('2026-12', 2.5), ('2027-01', 3.75)], start=2):
        monthly = _make_monthly_ridge_artifact(month, slope=slope, commit=commit)
        merged = append_monthly_ridge_artifact(
            cur_artifact, monthly,
            provenance=dict(baseline=cur_artifact['artifact_sha256'], monthly=monthly['artifact_sha256']),
        )
        next_archive = tmp_path / f'refresh-{month}.zip'
        refreshed_manifest = build_signal_model_refresh(
            baseline_release=cur_release,
            model_artifact=merged,
            code_commit=commit,
            destination=next_archive,
        )
        next_release, installed_manifest = install_package(next_archive, releases)
        _, next_sources = load_package_sources(next_release)
        verify_artifact_refresh_packages(
            cur_manifest, installed_manifest, old_sources=cur_sources, new_sources=next_sources,
        )
        verified_art = verify_packaged_model_artifact(installed_manifest, next_sources)
        assert installed_manifest == refreshed_manifest
        assert ('fitted_months' in installed_manifest['model_artifact']) is declare_fitted_months
        if declare_fitted_months:
            assert installed_manifest['model_artifact']['fitted_months'] == expected_count
        cur_release, cur_manifest, cur_sources, cur_artifact = (
            next_release, installed_manifest, next_sources, verified_art,
        )

    assert sorted(cur_artifact['models']) == ['2026-11', '2026-12', '2027-01']
    assert [cur_artifact['models'][m]['ridge_coef'][0] for m in ('2026-11', '2026-12', '2027-01')] == [
        1.25, 2.5, 3.75,
    ]
    assert all(cur_artifact['models'][m]['ridge_intercept'] == 0.25 for m in ('2026-11', '2026-12', '2027-01'))

    # Strict validation remains intact: mismatched fitted_months is still rejected.
    if declare_fitted_months:
        from factorlab.strategies.package import digest
        tampered = deepcopy(cur_manifest)
        tampered['model_artifact']['fitted_months'] = 2
        tampered['package_id'] = digest({k: v for k, v in tampered.items() if k != 'package_id'})
        with pytest.raises(ValueError, match='fitted_months mismatch'):
            verify_packaged_model_artifact(tampered, cur_sources)
