import inspect

import pytest

from factorlab.strategies.package_closure import package_compute_files


def test_entrypoint_is_only_root_and_sources_are_not_executed():
    sources = {
        'strategy.py': 'raise RuntimeError("must not execute")\nimport factorlab.strategies.protocol',
        'research_sources/offline.py': 'import importlib\nimportlib.import_module("anything")',
        'unrelated.py': 'not valid python !',
    }
    assert package_compute_files({'entrypoint': 'strategy:Strategy'}, sources) == {'strategy.py'}


def test_worker_synthetic_package_includes_deferred_conditional_and_research_imports():
    sources = {
        'strategy.py': 'def run():\n    from . import helper\nif False:\n    import factorlab_selected_strategy.optional',
        'helper.py': 'from .research_sources import fitted',
        'optional.py': '',
        'research_sources/__init__.py': 'from . import setup',
        'research_sources/setup.py': '',
        'research_sources/fitted.py': 'from factorlab.strategies.protocol import StrategySpec',
        'research_sources/offline.py': 'import importlib',
    }
    assert package_compute_files({'entrypoint': 'strategy:Strategy', 'package': True}, sources) == set(sources) - {'research_sources/offline.py'}


def test_parent_initializers_and_nested_absolute_imports():
    sources = {
        '__init__.py': 'import top_support',
        'top_support.py': '',
        'nested/__init__.py': 'from nested import support',
        'nested/support.py': '',
        'nested/strategy.py': 'import helpers.leaf',
        'helpers/__init__.py': 'import helpers.boot',
        'helpers/boot.py': '',
        'helpers/leaf.py': '',
        'offline.py': '',
    }
    assert package_compute_files({'entrypoint': 'nested.strategy:Strategy'}, sources) == set(sources) - {'offline.py'}


def test_synthetic_search_path_is_entry_directory():
    sources = {
        'nested/strategy.py': 'from . import helper',
        'nested/helper.py': 'from .deep import leaf',
        'nested/deep/leaf.py': 'from .. import helper',
        'helper.py': 'import importlib',
    }
    assert package_compute_files({'entrypoint': 'nested.strategy:Strategy', 'package': True}, sources) == set(sources) - {'helper.py'}


def test_root_initializer_relative_import():
    sources = {'__init__.py': 'from . import support', 'strategy.py': '', 'support.py': ''}
    assert package_compute_files({'entrypoint': 'strategy:Strategy', 'package': True}, sources) == set(sources)


@pytest.mark.parametrize('source', [
    'import importlib as loader',
    'from importlib import import_module as load',
    'import inspect',
    'import pkgutil',
    'loader = __import__',
    'from .research import *',
    'import sys\nsys._getframe().f_builtins["__import__"]("hidden")',
    'from sys import _getframe\n_getframe().f_builtins["__import__"]("hidden")',
    'runner = exec',
    'getattr(object, "__import__")',
    'globals()["load"]()',
    'sys.modules["module"]',
    'from sys import modules as registry',
    'from sys import path as search',
    'import sys as system\nsystem.path.append("other")',
    '__package__ = "other"',
    'obj.__dict__["load"]()',
    'loader.exec_module(module)',
    'from .. import helper',
    'this is not valid python !',
])
def test_unprovable_loading_requests_full_scan(source):
    assert package_compute_files({'entrypoint': 'strategy:Strategy'}, {'strategy.py': source}) is None


def test_reachable_dynamic_import_requests_full_scan():
    sources = {'strategy.py': 'from . import helper', 'helper.py': 'import runpy'}
    assert package_compute_files({'entrypoint': 'strategy:Strategy', 'package': True}, sources) is None


def test_relative_import_requires_worker_package_mode():
    assert package_compute_files({'entrypoint': 'strategy:Strategy'}, {
        'strategy.py': 'from . import helper', 'helper.py': '',
    }) is None


def test_absolute_sibling_import_is_conservatively_included():
    # Worker -I excludes cwd; only SOURCE_ROOT is added to sys.path. Including
    # a source sibling is conservative, not a claim that the worker imports it.
    sources = {'strategy.py': 'import sibling', 'sibling.py': '', 'offline.py': ''}
    assert package_compute_files({'entrypoint': 'strategy:Strategy'}, sources) == {
        'strategy.py', 'sibling.py',
    }


def test_synthetic_absolute_import_uses_entry_directory():
    sources = {
        'nested/strategy.py': 'import factorlab_selected_strategy.sibling',
        'nested/sibling.py': '',
        'sibling.py': 'import importlib',
    }
    assert package_compute_files({'entrypoint': 'nested.strategy:Strategy', 'package': True}, sources) == {
        'nested/strategy.py', 'nested/sibling.py',
    }


def test_module_package_collision_requests_full_scan():
    sources = {'strategy.py': 'import helper', 'helper.py': '', 'helper/__init__.py': ''}
    assert package_compute_files({'entrypoint': 'strategy:Strategy'}, sources) is None


def test_parent_initializer_reflection_requests_full_scan():
    sources = {'nested/strategy.py': '', 'nested/__init__.py': 'from importlib import import_module'}
    assert package_compute_files({'entrypoint': 'nested.strategy:Strategy'}, sources) is None


def test_helper_can_be_embedded_without_its_module():
    namespace = {}
    exec(inspect.getsource(package_compute_files), namespace)
    result = namespace['package_compute_files']({'entrypoint': 'strategy:Strategy'}, {
        'strategy.py': 'import factorlab.strategies.protocol',
        'unused.py': 'import importlib',
    })
    assert result == {'strategy.py'}
