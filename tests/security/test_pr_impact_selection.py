"""Impact selection pairs non-runtime references with genuine executable consumers."""
import ast
from pathlib import Path

import pytest
from tools.ci.pr_risk import (AnalysisCache, FLAGS, affected_consumers, classify,
                             contents, environment_selection, git, graph, select, tree)


@pytest.mark.parametrize('selected_node', [None, 'test_portable',
                                         'test_current_user_credential_available_in_independent_process'])
def test_cloud_runtime_preserves_precise_windows_credential_obligation(selected_node):
    from tools.ci.platform_contract import WINDOWS_NODES
    file = 'tests/integrations/test_binance_demo_runtime.py'
    targets = [file + '::' + selected_node] if selected_node else [file]
    selection = environment_selection('targeted', targets, {file}, [file], {file: ''}, False)
    rows = selection['matrix']
    linux = next(row for row in rows if row['os'] == 'ubuntu-24.04')
    windows = next(row for row in rows if row['os'] == 'windows-latest')
    assert linux['targets'] == targets
    assert set(windows['targets']) == set(targets)
    if selected_node != 'test_portable':
        assert 'cloud-software' in windows['capabilities']
        assert WINDOWS_NODES <= set(windows['targets']) or windows['targets'] == [file]


def test_capability_only_cloud_runtime_adds_windows_credential_execution():
    from tools.ci.platform_contract import WINDOWS_NODES
    file = 'tests/integrations/test_binance_demo_runtime.py'
    selection = environment_selection('none', [], {file}, [file], {file: ''}, False)
    windows = next(row for row in selection['matrix'] if row['os'] == 'windows-latest')
    linux = next(row for row in selection['matrix'] if row['os'] == 'ubuntu-24.04')
    assert set(windows['targets']) == WINDOWS_NODES
    assert linux['targets'] == [file]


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


@pytest.mark.parametrize('path', ['docs/validation/new/REPORT.md', 'docs/ci/guide.md',
                                 'docs/user/example.json', 'README.md'])
def test_unconsumed_document_has_no_software_matrix(tmp_path, path):
    base = init_repo(tmp_path)
    write(tmp_path, 'tools/ci/check.py', 'MESSAGE = "README.md docs/validation/new/REPORT.md"\n')
    base = commit(tmp_path)
    write(tmp_path, path, 'report')
    result = select(tmp_path, base, commit(tmp_path))
    assert not any(result[key] for key in FLAGS)
    assert result['selection'] == dict(scope='none', targets=[], matrix=[], capabilities=[],
                                       capability_reasons=[], expansions=[])


@pytest.mark.parametrize('source', [
    'INPUT = "README.md"',
    'MESSAGE = "see docs/validation/a/README.md for details"',
    'print("docs/validation/a/README.md")',
    'from pathlib import Path\nPath("docs/validation/a/README.md").write_text("result")',
    'from pathlib import Path\noutput = Path("docs/validation/a/README.md")\noutput.write_bytes(b"result")',
    '"""docs/validation/a/README.md"""',
    'def publish(out): (out / "README.md").write_text("result")',
])
def test_strings_outputs_and_basenames_do_not_create_edges(source):
    names = ['README.md', 'docs/validation/a/README.md', 'docs/validation/b/README.md']
    edges, unknown = graph({'tools/ci/check.py': source}, names)
    assert edges == {}
    assert unknown == {}


@pytest.mark.parametrize('source', [
    'from pathlib import Path\nPath("docs/validation/a/README.md").read_text()',
    'from pathlib import Path\np = Path("docs/validation/a/README.md")\np.read_bytes()',
    'open("docs/validation/a/README.md").read()',
    'from pathlib import Path\nPath("out.md").write_text(Path("docs/validation/a/README.md").read_text())',
    'from pathlib import Path\ndef read(p): return p.read_text()\nread(Path("docs/validation/a/README.md"))',
])
def test_only_actual_read_path_is_a_dependency(source):
    names = ['README.md', 'docs/validation/a/README.md', 'docs/validation/b/README.md']
    edges, unknown = graph({'tools/ci/check.py': source}, names)
    assert edges == {'docs/validation/a/README.md': {'tools/ci/check.py'}}
    assert edges.kinds[('docs/validation/a/README.md', 'tools/ci/check.py')] == {'data'}
    assert unknown == {}


def test_read_document_runs_its_actual_test_not_control_review(tmp_path):
    init_repo(tmp_path)
    write(tmp_path, 'docs/validation/input.json', '{}')
    write(tmp_path, 'tools/data/read.py', 'from pathlib import Path\ndef read(): return Path("docs/validation/input.json").read_text()')
    write(tmp_path, 'tests/evidence/test_read.py', 'from tools.data.read import read\ndef test_read(): assert read()')
    base = commit(tmp_path)
    write(tmp_path, 'docs/validation/input.json', '{"value": 1}')
    result = select(tmp_path, base, commit(tmp_path))
    assert result['selection']['scope'] == 'targeted'
    assert result['targeted_tests'] == ['tests/evidence/test_read.py']
    assert not result['review'] and not result['package']


def test_local_test_edit_selects_one_node_without_reverse_string_spread(tmp_path):
    init_repo(tmp_path)
    target = 'tests/integrations/test_binance.py'
    source = 'def test_one(): assert 1 == 1\ndef test_two(): assert 2 == 2\n'
    write(tmp_path, target, source)
    write(tmp_path, 'tools/ci/report.py', 'MESSAGE = "tests/integrations/test_binance.py"')
    write(tmp_path, 'tests/research/test_unrelated.py', 'def test_other(): pass')
    base = commit(tmp_path)
    write(tmp_path, target, source.replace('1 == 1', '1 != 2'))
    result = select(tmp_path, base, commit(tmp_path))
    assert result['targeted_tests'] == [target]
    assert result['selection']['targets'] == [target + '::test_one']
    assert not any(result[key] for key in FLAGS)


@pytest.mark.parametrize('market', ['binance_futures_trading', 'alpaca'])
def test_market_local_changes_do_not_run_other_market_or_research(tmp_path, market):
    init_repo(tmp_path)
    for name in ('binance_futures_trading', 'alpaca'):
        write(tmp_path, f'src/factorlab/integrations/{name}/adapter.py', 'VALUE = 1')
        write(tmp_path, f'tests/integrations/test_{name}.py', f'from factorlab.integrations.{name}.adapter import VALUE\ndef test_value(): pass')
    write(tmp_path, 'tests/research/test_unrelated.py', 'def test_research(): pass')
    base = commit(tmp_path)
    write(tmp_path, f'src/factorlab/integrations/{market}/adapter.py', 'VALUE = 2')
    result = select(tmp_path, base, commit(tmp_path))
    assert result['targeted_tests'] == [f'tests/integrations/test_{market}.py']
    assert not any(result[key] for key in FLAGS)


def test_shared_cash_contract_reaches_both_actual_market_consumers(tmp_path):
    init_repo(tmp_path)
    write(tmp_path, 'src/factorlab/trading/cash_flow.py', 'VALUE = 1')
    for name in ('binance_futures_trading', 'alpaca'):
        write(tmp_path, f'src/factorlab/integrations/{name}/adapter.py', 'from factorlab.trading.cash_flow import VALUE')
        write(tmp_path, f'tests/integrations/test_{name}.py', f'from factorlab.integrations.{name}.adapter import VALUE\ndef test_cash(): pass')
    base = commit(tmp_path)
    write(tmp_path, 'src/factorlab/trading/cash_flow.py', 'VALUE = 2')
    result = select(tmp_path, base, commit(tmp_path))
    assert set(result['targeted_tests']) == {f'tests/integrations/test_{name}.py' for name in ('alpaca', 'binance_futures_trading')}
    assert {row['python'] for row in result['selection']['matrix']} == {'3.13', '3.14'}
    assert not result['review'] and not result['package']


@pytest.mark.parametrize('change', ['rename', 'delete', 'new'])
def test_structural_change_preserves_before_and_after_consumers(tmp_path, change):
    init_repo(tmp_path)
    write(tmp_path, 'src/factorlab/factors/a.py', 'VALUE = 1')
    write(tmp_path, 'tests/research/test_factor.py', 'from factorlab.factors.a import VALUE\ndef test_value(): pass')
    base = commit(tmp_path)
    if change == 'delete':
        (tmp_path / 'src/factorlab/factors/a.py').unlink()
    else:
        write(tmp_path, 'src/factorlab/factors/b.py', 'VALUE = 2')
        if change == 'rename':
            (tmp_path / 'src/factorlab/factors/a.py').unlink()
            write(tmp_path, 'tests/research/test_factor.py', 'from factorlab.factors.b import VALUE\ndef test_value(): pass')
        else:
            write(tmp_path, 'tests/research/test_new.py', 'from factorlab.factors.b import VALUE\ndef test_new(): pass')
    result = select(tmp_path, base, commit(tmp_path))
    assert not result['current']
    assert 'tests/research/test_factor.py' in result['targeted_tests'] if change != 'new' else 'tests/research/test_new.py' in result['targeted_tests']


def test_dynamic_loader_selects_its_actual_test_consumer(tmp_path):
    init_repo(tmp_path)
    write(tmp_path, 'src/factorlab/models/loader.py', 'from importlib import import_module\ndef load(name): return import_module(name)')
    write(tmp_path, 'src/factorlab/models/a.py', 'VALUE = 1')
    write(tmp_path, 'tests/research/test_model.py', 'from factorlab.models.loader import load\ndef test_load(): load(input())')
    write(tmp_path, 'tests/research/test_factor.py', 'from factorlab.factors.a import VALUE\ndef test_factor(): pass')
    base = commit(tmp_path)
    write(tmp_path, 'src/factorlab/models/a.py', 'VALUE = 2')
    result = select(tmp_path, base, commit(tmp_path))
    assert not result['current']
    assert result['targeted_tests'] == ['tests/research/test_model.py']


def test_unbounded_loader_requires_full_for_code_not_inert_document(tmp_path):
    init_repo(tmp_path)
    write(tmp_path, 'src/factorlab/cli.py', 'import importlib\nimportlib.import_module(input())')
    base = commit(tmp_path)
    write(tmp_path, 'docs/validation/report.md', 'ordinary report')
    docs = commit(tmp_path)
    assert select(tmp_path, base, docs)['selection']['scope'] == 'none'
    write(tmp_path, 'src/factorlab/factors/a.py', 'VALUE = 1')
    result = select(tmp_path, docs, commit(tmp_path))
    assert result['current'] and result['locking']
    assert not result['review']


@pytest.mark.parametrize('base_exists,head_exists', [(True, False), (False, True), (True, True)])
def test_full_selection_requires_posix_execution_even_without_changed_consumers(base_exists, head_exists):
    mailbox = 'tests/integrations/test_demo_signed_mailbox.py'
    selection = environment_selection('full', [], set(), [], {mailbox} if head_exists else {},
                                      False, {mailbox} if base_exists else {})
    linux = next(row for row in selection['matrix'] if row['os'] == 'ubuntu-24.04')
    assert (linux['python'], linux['arch'], linux['scope']) == ('3.13', 'x64', 'targeted')
    prefix = 'tests/integrations/test_demo_signed_mailbox.py::'
    assert linux['targets'] == [prefix + 'test_mailbox_creates_private_database_with_public_umask',
                                prefix + 'test_reopening_mailbox_preserves_existing_sqlite_locks']
    assert set(selection['targets']) == set(linux['targets'])
    assert all(row['scope'] == 'full' for row in selection['matrix'] if row['os'] == 'windows-latest')


@pytest.mark.parametrize('base_exists,head_exists', [(True, False), (False, True), (True, True)])
def test_full_selection_requires_exact_runtime_reference_linux_nodes(base_exists, head_exists):
    module = 'tests/integrations/test_runtime_references.py'
    selection = environment_selection('full', [], set(), [], {module} if head_exists else {},
                                      False, {module} if base_exists else {})
    linux = next(row for row in selection['matrix'] if row['os'] == 'ubuntu-24.04')
    assert (linux['python'], linux['arch'], linux['scope']) == ('3.13', 'x64', 'targeted')
    assert linux['targets'] == [
        module + '::test_abandonment_excludes_active_operations_and_invalidates_saved_proof',
        module + '::test_reference_publication_excludes_retention_contender']
    assert set(selection['targets']) == set(linux['targets'])


@pytest.mark.parametrize('base_exists,head_exists', [(True, False), (False, True), (True, True)])
def test_full_selection_requires_exact_release_reference_linux_node(base_exists, head_exists):
    module = 'tests/integrations/test_release_runtime_references.py'
    selection = environment_selection('full', [], set(), [], {module} if head_exists else {},
                                      False, {module} if base_exists else {})
    linux = next(row for row in selection['matrix'] if row['os'] == 'ubuntu-24.04')
    assert (linux['python'], linux['arch'], linux['scope']) == ('3.13', 'x64', 'targeted')
    assert linux['targets'] == [
        module + '::test_preparation_pins_prevent_deletion_until_explicit_abandonment']
    assert set(selection['targets']) == set(linux['targets'])
    assert all(row['scope'] == 'full' for row in selection['matrix'] if row['os'] == 'windows-latest')


def test_full_selection_does_not_require_not_yet_introduced_posix_feature():
    selection = environment_selection('full', [], set(), [], {}, False, {})
    assert {row['os'] for row in selection['matrix']} == {'windows-latest'}


def test_ast_fragment_execution_keeps_imported_probe_provenance():
    texts = {
        'src/factorlab/strategies/runtime_migration.py': '_PROBE = "def identity(): return 1"',
        'src/factorlab/integrations/alpaca/adapter.py': 'VALUE = 1',
        'tests/integrations/test_probe.py': 'import ast\nfrom factorlab.strategies.runtime_migration import _PROBE\nnode = next(node for node in ast.parse(_PROBE).body)\nexec(compile(ast.Module(body=[node], type_ignores=[]), "<probe>", "exec"), {})',
    }
    edges, unknown = graph(texts, texts)
    assert 'tests/integrations/test_probe.py' in edges['src/factorlab/strategies/runtime_migration.py']
    assert 'src/factorlab/integrations/alpaca/adapter.py' not in edges
    assert not unknown


def test_parameterized_transition_reads_resolve_imported_path_constants():
    transition = 'tools/migration/binance_transition.json'
    texts = {
        'tools/migrate.py': 'from pathlib import Path\nTRANSITION = Path(__file__).parent / "migration/binance_transition.json"',
        'tests/integrations/test_transition.py': 'import pytest\nfrom tools import migrate\n@pytest.mark.parametrize("mode,path", [("recover", migrate.TRANSITION)])\ndef test_admission(mode, path): return path.read_text()',
    }
    edges, _ = graph(texts, [*texts, transition])
    assert edges[transition] == {'tests/integrations/test_transition.py'}


def test_unconsumed_serialized_research_record_does_not_require_software(tmp_path):
    base = init_repo(tmp_path)
    write(tmp_path, 'configs/research/protocol.json', '{"status": "PRE_OUTCOME_SPECIFICATION"}')
    result = select(tmp_path, base, commit(tmp_path))
    assert result['selection']['scope'] == 'none'
    assert not any(result[flag] for flag in FLAGS)


def test_import_name_adapter_preserves_parameter_and_reviewed_mapping():
    texts = {'tools/read.py': 'from importlib import import_module\nADAPTER = {"old": "factorlab.factors.a"}\ndef load(name): return import_module(ADAPTER.get(name, name))\nload("old")',
             'src/factorlab/factors/a.py': 'VALUE = 1',
             'src/factorlab/factors/b.py': 'VALUE = 2'}
    edges, unknown = graph(texts, texts)
    assert edges['src/factorlab/factors/a.py'] == {'tools/read.py'}
    assert 'src/factorlab/factors/b.py' not in edges
    assert not unknown


def test_named_literal_compile_tracks_only_executed_imports():
    texts = {'tools/read.py': 'SOURCE = "from factorlab.factors.a import VALUE"\nexec(compile(SOURCE, "<frozen>", "exec"))',
             'src/factorlab/factors/a.py': 'VALUE = 1',
             'src/factorlab/factors/b.py': 'VALUE = 2'}
    edges, unknown = graph(texts, texts)
    assert edges['src/factorlab/factors/a.py'] == {'tools/read.py'}
    assert 'src/factorlab/factors/b.py' not in edges
    assert not unknown


def test_arbitrary_eval_method_is_not_dynamic_execution():
    edges, unknown = graph({'src/factorlab/models/z.py': 'def check(model, value): return model.eval(value)'}, [])
    assert edges == {} and unknown == {}


def test_static_file_loader_and_relative_root_provenance():
    source = 'from pathlib import Path\nimport importlib.util\nROOT = Path(__file__).resolve().parents[2]\nMODULE = ROOT / "tools" / "data" / "audit.py"\nimportlib.util.spec_from_file_location("audit", MODULE)'
    edges, unknown = graph({'tests/evidence/test_audit.py': source}, ['tools/data/audit.py'])
    assert edges == {'tools/data/audit.py': {'tests/evidence/test_audit.py'}}
    assert unknown == {}


def test_glob_only_matches_read_sink_not_documentation():
    names = ['docs/a/input.json', 'docs/b/input.json', 'docs/a/result.csv']
    source = 'from pathlib import Path\nMESSAGE = "docs/*/result.csv"\nfor p in Path("docs").glob("*/input.json"): p.read_text()'
    edges, _ = graph({'tools/read.py': source}, names)
    assert set(edges) == {'docs/a/input.json', 'docs/b/input.json'}


@pytest.mark.parametrize('path', ['.github/workflows/factorlab-pr.yml', 'tools/ci/pr_risk.py',
                                  'tests/security/test_pr_risk.py', 'conftest.py', 'pytest.ini'])
def test_control_changes_cannot_approve_themselves(path):
    assert all(classify([path])[flag] for flag in FLAGS)


def test_python_dependencies_require_compatibility_and_package_not_control_review():
    result = classify(['requirements/dev.txt'])
    assert result['current'] and result['package'] and not result['review']


def test_pytest_plugin_registration_is_control_plane(tmp_path):
    base = init_repo(tmp_path)
    write(tmp_path, 'tests/evidence/test_plugin.py', 'pytest_plugins = ["plugin"]')
    result = select(tmp_path, base, commit(tmp_path))
    assert all(result[flag] for flag in FLAGS)


@pytest.mark.parametrize('path', ['docs/validation/x:stream.md', 'tools/data/../audit.py',
                                  'tests/evidence/test_bad.py::test_one'])
def test_noncanonical_paths_fail_closed(path):
    assert all(classify([path])[flag] for flag in FLAGS)


def test_git_blob_cache_reuses_unchanged_syntax_across_trees(tmp_path, monkeypatch):
    init_repo(tmp_path)
    write(tmp_path, 'src/factorlab/factors/a.py', 'VALUE = 1')
    write(tmp_path, 'tests/research/test_a.py', 'from factorlab.factors.a import VALUE\ndef test_a(): pass')
    base = commit(tmp_path)
    write(tmp_path, 'src/factorlab/factors/a.py', 'VALUE = 2')
    head = commit(tmp_path)
    original, parsed = ast.parse, []
    def parse(source, **kwargs):
        parsed.append(source)
        return original(source, **kwargs)
    monkeypatch.setattr(ast, 'parse', parse)
    cache = AnalysisCache()
    first = select(tmp_path, base, head, cache)
    assert len(parsed) == 3
    parsed.clear()
    second = select(tmp_path, base, head, cache)
    assert second == first
    assert parsed == []


def test_cross_module_relative_import_consumers_are_preserved(tmp_path):
    write(tmp_path, 'src/factorlab/models/base.py', 'class Model: pass')
    write(tmp_path, 'src/factorlab/data/admission.py', 'from ..models.base import Model')
    assert 'src/factorlab/data/admission.py' in affected_consumers(tmp_path, ['src/factorlab/models/base.py'])


@pytest.mark.parametrize('entry,module,capability,expected_os', [
    ('tests/research/acceptance_colab_linux.py', 'src/factorlab/colab/job.py', 'colab-linux-locking', {'ubuntu-24.04'}),
    ('tests/research/test_grid_batch_inputs.py', 'src/factorlab/research/grid_simulation/inputs.py', 'grid-economics', {'windows-latest', 'ubuntu-24.04'}),
    ('tests/integrations/test_disaster_recovery.py', 'src/factorlab/integrations/disaster_recovery.py', 'arm64-recovery', {'windows-latest', 'ubuntu-24.04'}),
])
def test_special_capabilities_follow_actual_entry_consumers(tmp_path, entry, module, capability, expected_os):
    init_repo(tmp_path)
    write(tmp_path, module, 'VALUE = 1')
    imported = module.removeprefix('src/').removesuffix('.py').replace('/', '.')
    write(tmp_path, entry, f'from {imported} import VALUE\ndef test_entry(): pass')
    base = commit(tmp_path)
    write(tmp_path, module, 'VALUE = 2')
    result = select(tmp_path, base, commit(tmp_path))
    selection = result['selection']
    assert capability in selection['capabilities']
    assert {row['os'] for row in selection['matrix']} == expected_os
    assert any(entry in row['targets'] and capability in row['capabilities'] for row in selection['matrix'])
    if capability == 'arm64-recovery':
        assert any(row['arch'] == 'arm64' for row in selection['matrix'])
    assert not result['review'] and not result['package']


def test_lazy_exports_follow_requested_symbol_without_importing_siblings():
    package = 'src/factorlab/models/__init__.py'
    body = '_EXPORTS = {"A": ".a", "B": ".b"}\ndef __getattr__(name):\n module_name = _EXPORTS.get(name)\n from importlib import import_module\n return getattr(import_module(module_name, __name__), name)\n'
    texts = {package: body, 'src/factorlab/models/a.py': 'VALUE = 1',
             'src/factorlab/models/b.py': 'VALUE = 2',
             'tests/research/test_a.py': 'from factorlab.models import A',
             'tests/research/test_b.py': 'import factorlab.models as m\nm.B'}
    edges, unknown = graph(texts, texts)
    assert edges['src/factorlab/models/a.py'] == {'tests/research/test_a.py'}
    assert edges['src/factorlab/models/b.py'] == {'tests/research/test_b.py'}
    assert package not in unknown


def test_imported_helper_path_arguments_reach_only_read_sinks():
    names = ['docs/a/input.json', 'docs/b/input.json', 'docs/output.json']
    texts = {
        'src/factorlab/data/io.py': 'from pathlib import Path\ndef read(path): return Path(path).read_text()\ndef write(path): Path(path).write_text("output")',
        'src/factorlab/data/wrapper.py': 'from factorlab.data.io import read\ndef load(path): return read(path)',
        'tools/read.py': 'from factorlab.data.wrapper import load\nload("docs/a/input.json")',
        'tools/write.py': 'from factorlab.data.io import write\nwrite("docs/output.json")',
    }
    edges, _ = graph(texts, [*names, *texts])
    assert edges['docs/a/input.json'] == {'tools/read.py'}
    assert 'docs/b/input.json' not in edges and 'docs/output.json' not in edges


@pytest.mark.parametrize('source', [
    'from pathlib import Path\ndef read(path="docs/input.txt"): return Path(path).read_text()\nread()',
    'from pathlib import Path\nPath("docs").joinpath("input.txt").read_text()',
    'open(file="docs/input.txt").read()',
])
def test_reader_defaults_joinpath_and_keyword_inputs(source):
    edges, _ = graph({'tools/read.py': source}, ['docs/input.txt'])
    assert edges['docs/input.txt'] == {'tools/read.py'}


def test_reexported_reader_routes_arguments():
    texts = {
        'src/factorlab/data/io.py': 'from pathlib import Path\ndef read(path): return Path(path).read_text()',
        'src/factorlab/data/__init__.py': 'from .io import read',
        'tools/read.py': 'from factorlab.data import read\nread("docs/input.txt")',
    }
    edges, _ = graph(texts, [*texts, 'docs/input.txt'])
    assert 'tools/read.py' in edges['docs/input.txt']


def test_test_node_selection_includes_same_file_callers(tmp_path):
    init_repo(tmp_path)
    path = 'tests/research/test_calls.py'
    source = 'def test_helper(): assert 1 == 1\ndef test_caller(): test_helper()\ndef test_other(): pass\n'
    write(tmp_path, path, source)
    base = commit(tmp_path)
    write(tmp_path, path, source.replace('1 == 1', '1 != 2'))
    result = select(tmp_path, base, commit(tmp_path))
    assert result['selection']['targets'] == [path + '::test_caller', path + '::test_helper']


def test_unknown_loader_can_consume_sources_outside_its_directory(tmp_path):
    init_repo(tmp_path)
    write(tmp_path, 'src/factorlab/models/loader.py', 'from importlib import import_module\ndef load(name): return import_module(name)')
    write(tmp_path, 'src/factorlab/factors/a.py', 'VALUE = 1')
    write(tmp_path, 'tests/research/test_loader.py', 'from factorlab.models.loader import load\ndef test_load(): load(input())')
    base = commit(tmp_path)
    write(tmp_path, 'src/factorlab/factors/a.py', 'VALUE = 2')
    result = select(tmp_path, base, commit(tmp_path))
    assert 'tests/research/test_loader.py' in result['targeted_tests']


def test_open_read_and_write_modes_are_distinct():
    source = 'from pathlib import Path\na=Path("input.json")\na.open("r")\nPath("output.json").open("w")\nopen("append.json", "a")'
    edges, _ = graph({'tools/read.py': source}, ['input.json', 'output.json', 'append.json'])
    assert edges == {'input.json': {'tools/read.py'}}


def test_bounded_expansion_does_not_activate_unrelated_demo_scope(tmp_path):
    init_repo(tmp_path)
    write(tmp_path, 'src/factorlab/demo.py', 'import importlib\nimportlib.import_module(namespace + "." + name)')
    write(tmp_path, 'src/factorlab/strategies/worker.py', 'import importlib\ndef load(module): return importlib.import_module(module)')
    write(tmp_path, 'src/factorlab/strategies/protocol.py', 'VALUE = 1')
    write(tmp_path, 'tests/integrations/test_worker.py', 'from factorlab.strategies.worker import load\ndef test_worker(): pass')
    write(tmp_path, 'src/factorlab/models/a.py', 'VALUE = 1')
    write(tmp_path, 'tests/research/test_model.py', 'from factorlab.models.a import VALUE\ndef test_model(): pass')
    base = commit(tmp_path)
    write(tmp_path, 'src/factorlab/strategies/protocol.py', 'VALUE = 2')
    result = select(tmp_path, base, commit(tmp_path))
    assert not result['current']
    assert result['targeted_tests'] == ['tests/integrations/test_worker.py']
    assert not any(expansion['path'] == 'src/factorlab/demo.py' for expansion in result['selection']['expansions'])


def test_inert_inventory_not_parsed_but_executable_doc_consumer_is(tmp_path):
    init_repo(tmp_path)
    evidence, consumer = 'docs/validation/history.json', 'docs/validation/verify.py'
    write(tmp_path, evidence, '["src/factorlab/ignored.py"]')
    write(tmp_path, consumer, f'from pathlib import Path\nPath({evidence!r}).read_text()')
    revision = commit(tmp_path)
    entries = tree(tmp_path, revision)
    texts = contents(tmp_path, entries)
    assert evidence not in texts and consumer in texts
    edges, _ = graph(texts, entries)
    assert edges[evidence] == {consumer}


def test_ast_fragment_execution_keeps_imported_probe_provenance():
    texts = {
        'src/factorlab/runtime_migration.py': '_PROBE = "def identity(): return 1"',
        'tests/integrations/test_probe.py': '''import ast
from factorlab.runtime_migration import _PROBE
node = next(n for n in ast.parse(_PROBE).body if isinstance(n, ast.FunctionDef))
exec(compile(ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[])), "probe", "exec"))
''',
    }
    edges, unknown = graph(texts, [*texts, 'src/factorlab/integrations/alpaca.py'])
    assert 'tests/integrations/test_probe.py' in edges['src/factorlab/runtime_migration.py']
    assert 'src/factorlab/integrations/alpaca.py' not in edges
    assert unknown == {}


def test_parameterized_transition_reads_resolve_imported_constants():
    texts = {
        'tools/migrate.py': 'from pathlib import Path\nTRANSITION = Path(__file__).parent / "migration/binance.json"',
        'tests/integrations/test_migrate.py': '''import pytest
from tools import migrate
@pytest.mark.parametrize("mode,path", [("recovery", migrate.TRANSITION)])
def test_transition(mode, path):
    path.read_text()
''',
    }
    edges, _ = graph(texts, [*texts, 'tools/migration/binance.json', 'tools/migration/alpaca.json'])
    assert 'tests/integrations/test_migrate.py' in edges['tools/migration/binance.json']
    assert 'tools/migration/alpaca.json' not in edges


def test_comprehension_reads_keep_glob_path_provenance():
    source = 'from pathlib import Path\ncontents = {p: p.read_bytes() for p in sorted(Path("inputs").rglob("*.json"))}'
    edges, _ = graph({'tools/read.py': source}, ['inputs/nested/a.json', 'outputs/a.json'])
    assert edges == {'inputs/nested/a.json': {'tools/read.py'}}


@pytest.mark.parametrize('path', [
    'src/factorlab/strategies/dual_ma_cli.py',
    'src/factorlab/strategies/exploratory_real.py',
    'src/factorlab/strategies/real_comparison.py',
])
def test_report_source_inventory_does_not_consume_unrelated_business_code(path):
    source = '''from pathlib import Path
import hashlib
package = Path("src/factorlab")
manifest = dict(source_sha256={str(p): hashlib.sha256(p.read_bytes()).hexdigest()
                              for p in sorted(package.rglob("*.py"))})
'''
    edges, _ = graph({path: source}, ['src/factorlab/integrations/alpaca.py'])
    assert 'src/factorlab/integrations/alpaca.py' not in edges


def test_operational_source_hash_remains_an_input():
    source = '''from pathlib import Path
import hashlib
if hashlib.sha256(Path("src/factorlab/strategy.py").read_bytes()).hexdigest() != expected:
    raise ValueError("identity changed")
'''
    edges, _ = graph({'src/factorlab/strategies/real_comparison.py': source},
                     ['src/factorlab/strategy.py'])
    assert edges['src/factorlab/strategy.py'] == {'src/factorlab/strategies/real_comparison.py'}


def test_top_level_tool_falls_back_to_its_imported_contract(tmp_path):
    init_repo(tmp_path)
    write(tmp_path, 'src/factorlab/data/cache.py', 'def read(): return 1')
    write(tmp_path, 'tools/prepare.py', 'from factorlab.data.cache import read\ndef prepare(): return read()')
    write(tmp_path, 'tests/data/test_cache.py', 'from factorlab.data.cache import read\ndef test_read(): assert read() == 1')
    base = commit(tmp_path)
    write(tmp_path, 'tools/prepare.py', 'from factorlab.data.cache import read\ndef prepare(): return [read()]')
    result = select(tmp_path, base, commit(tmp_path))
    assert not result['current']
    assert result['targeted_tests'] == ['tests/data/test_cache.py']
    assert any(item['rule'] == 'imported-contract-coverage' for item in result['selection']['expansions'])


def test_installed_smoke_imports_distribution_not_tools():
    texts = {'tools/migration/installed_smoke.py': 'import importlib\nimportlib.import_module(module)',
             'src/factorlab/models/a.py': 'VALUE = 1', 'tools/research/a.py': 'VALUE = 1'}
    edges, _ = graph(texts, texts)
    assert edges['src/factorlab/models/a.py'] == {'tools/migration/installed_smoke.py'}
    assert 'tools/research/a.py' not in edges
