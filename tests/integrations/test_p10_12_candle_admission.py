import ast
from copy import deepcopy
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess

import pytest


@pytest.fixture
def migration(monkeypatch):
    tools = Path(__file__).resolve().parents[2] / 'tools'
    monkeypatch.syspath_prepend(str(tools))
    spec = importlib.util.spec_from_file_location('candle_migration', tools / 'migrate_p10_12_binance_candles.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def transition(migration):
    before = dict(manifest={'validation_scope': 'DEMO_ONLY'},
        binding={'runtime_sha256': 'old', 'package_id': 'fixed'},
        sources={migration.SOURCE: migration.PAIR[0], 'other': 'fixed'},
        dependencies={'wheel': 'fixed'}, interpreter={'python': 'fixed'})
    after = deepcopy(before)
    after['binding']['runtime_sha256'] = 'new'
    after['sources'][migration.SOURCE] = migration.PAIR[1]
    return before, after


def test_exact_pair_preserves_original_probes(migration, transition):
    original = deepcopy(transition)
    migration.qualify(*transition, transition[0]['manifest'], set(), set())
    assert transition == original


@pytest.mark.parametrize('key', ['sources', 'dependencies', 'interpreter', 'binding', 'manifest'])
def test_other_changes_rejected(migration, transition, key):
    transition[1][key]['unexpected'] = 'changed'
    with pytest.raises(ValueError):
        migration.qualify(*transition, transition[0]['manifest'], set(), set())


@pytest.mark.parametrize('side', [0, 1])
def test_compute_and_unknown_versions_rejected(migration, transition, side):
    closures = [set(), set()]
    closures[side].add(migration.SOURCE)
    with pytest.raises(ValueError, match='compute closure'):
        migration.qualify(*transition, transition[0]['manifest'], *closures)
    transition[side]['sources'][migration.SOURCE] = 'unreviewed'
    with pytest.raises(ValueError, match='source pair'):
        migration.qualify(*transition, transition[0]['manifest'], set(), set())


def test_exact_pair_matches_reviewed_sources(migration):
    from factorlab.strategies.runtime_migration import _PROBE
    node = next(node for node in ast.parse(_PROBE).body
        if isinstance(node, ast.FunctionDef) and node.name == 'ast_identity')
    namespace = dict(ast=ast, json=json, sha256=hashlib.sha256)
    exec(compile(ast.Module(body=[node], type_ignores=[]), '<identity>', 'exec'), namespace)
    root = Path(__file__).resolve().parents[2]
    path = 'src/' + migration.SOURCE.replace('.', '/') + '.py'
    previous = subprocess.check_output(['git', 'show', '7ac628d:' + path], cwd=root)
    replacement = subprocess.check_output(['git', 'show', 'd3a0ff0:' + path], cwd=root)
    assert tuple(namespace['ast_identity'](ast.parse(source))
        for source in (previous, replacement)) == migration.PAIR
    for name, pair in migration.MARGIN_PAIRS.items():
        path = 'src/' + name.replace('.', '/') + '.py'
        previous = subprocess.check_output(['git', 'show', 'f602980:' + path], cwd=root)
        replacement = subprocess.check_output(['git', 'show', '7a5504ed:' + path], cwd=root)
        assert tuple(namespace['ast_identity'](ast.parse(source))
            for source in (previous, replacement)) == pair


@pytest.mark.parametrize('repair', ['fresh_funding', 'account_margin'])
def test_funding_transition_is_exact_and_retains_all_other_guards(migration, transition, repair):
    pairs = migration.FUNDING_PAIRS if repair == 'fresh_funding' else migration.MARGIN_PAIRS
    options = {repair: True}
    before, after = transition
    after['sources'][migration.SOURCE] = before['sources'][migration.SOURCE]
    for name, pair in pairs.items():
        before['sources'][name], after['sources'][name] = pair
    migration.qualify(before, after, before['manifest'], set(), set(), **options)
    for name in pairs:
        with pytest.raises(ValueError, match='compute closure'):
            migration.qualify(before, after, before['manifest'], {name}, set(), **options)
        changed = deepcopy(after)
        changed['sources'][name] = 'unreviewed'
        with pytest.raises(ValueError, match='source pair'):
            migration.qualify(before, changed, before['manifest'], set(), set(), **options)
    changed = deepcopy(after)
    changed['sources']['other'] = 'changed'
    with pytest.raises(ValueError, match='sources'):
        migration.qualify(before, changed, before['manifest'], set(), set(), **options)


@pytest.mark.parametrize('changed', [None, 'sources', 'dependencies', 'interpreter', 'binding', 'manifest'])
def test_quote_clock_pair_retains_other_identity_guards(migration, transition, changed):
    before, after = transition
    before['sources'][migration.SOURCE], after['sources'][migration.SOURCE] = migration.QUOTE_PAIR
    if changed is None:
        migration.qualify(before, after, before['manifest'], set(), set(), quote_clock=True)
    else:
        after[changed]['unexpected'] = 'changed'
        with pytest.raises(ValueError):
            migration.qualify(before, after, before['manifest'], set(), set(), quote_clock=True)


@pytest.mark.parametrize('side', [0, 1])
def test_quote_clock_rejects_compute_imports_and_unknown_sources(migration, transition, side):
    before, after = transition
    before['sources'][migration.SOURCE], after['sources'][migration.SOURCE] = migration.QUOTE_PAIR
    closures = [set(), set()]
    closures[side].add(migration.SOURCE)
    with pytest.raises(ValueError, match='compute closure'):
        migration.qualify(before, after, before['manifest'], *closures, quote_clock=True)
    transition[side]['sources'][migration.SOURCE] = 'unreviewed'
    with pytest.raises(ValueError, match='source pair'):
        migration.qualify(before, after, before['manifest'], set(), set(), quote_clock=True)


@pytest.mark.parametrize('repair', ['quote_clock', 'fresh_funding'])
def test_historical_repairs_reject_changed_strategy_identity(migration, transition, repair):
    before, after = transition
    after['sources'][migration.SOURCE] = before['sources'][migration.SOURCE]
    pairs = {migration.SOURCE: migration.QUOTE_PAIR} if repair == 'quote_clock' else migration.FUNDING_PAIRS
    for name, pair in pairs.items():
        before['sources'][name], after['sources'][name] = pair
    before['binding']['strategy_id'] = 'reviewed-strategy'
    after['binding']['strategy_id'] = 'different-strategy'
    with pytest.raises(ValueError):
        migration.qualify(before, after, before['manifest'], set(), set(), **{repair: True})


def test_quote_clock_pair_binds_reviewed_sources(migration):
    from factorlab.strategies.runtime_migration import _PROBE
    node = next(node for node in ast.parse(_PROBE).body
        if isinstance(node, ast.FunctionDef) and node.name == 'ast_identity')
    namespace = dict(ast=ast, json=json, sha256=hashlib.sha256)
    exec(compile(ast.Module(body=[node], type_ignores=[]), '<identity>', 'exec'), namespace)
    root = Path(__file__).resolve().parents[2]
    path = 'src/' + migration.SOURCE.replace('.', '/') + '.py'
    previous = subprocess.check_output(['git', 'show', 'dcff4f477262d268dff0924c9634a2ae491d76aa:' + path], cwd=root)
    replacement = subprocess.check_output(['git', 'show', 'd5af12ff1f1bc4be80e7840d9739067698b01e72:' + path], cwd=root)
    assert tuple(namespace['ast_identity'](ast.parse(source))
        for source in (previous, replacement)) == migration.QUOTE_PAIR


def test_funding_pairs_bind_reviewed_sources(migration):
    from factorlab.strategies.runtime_migration import _PROBE
    node = next(node for node in ast.parse(_PROBE).body
        if isinstance(node, ast.FunctionDef) and node.name == 'ast_identity')
    namespace = dict(ast=ast, json=json, sha256=hashlib.sha256)
    exec(compile(ast.Module(body=[node], type_ignores=[]), '<identity>', 'exec'), namespace)
    root = Path(__file__).resolve().parents[2]
    for name, pair in migration.FUNDING_PAIRS.items():
        path = 'src/' + name.replace('.', '/') + '.py'
        previous = subprocess.check_output(['git', 'show', 'd3a0ff066719fddec3d402a60d4cb9c154d06142:' + path], cwd=root)
        replacement = subprocess.check_output(['git', 'show', 'dcff4f477262d268dff0924c9634a2ae491d76aa:' + path], cwd=root)
        assert tuple(namespace['ast_identity'](ast.parse(source))
            for source in (previous, replacement)) == pair
