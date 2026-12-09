"""Relative, delayed and type-only imports use one dependency measurement rule."""
import importlib.util
from pathlib import Path


spec = importlib.util.spec_from_file_location(
    'core_dependencies', Path(__file__).resolve().parents[1] / 'tools/validation/core_dependencies.py')
analysis = importlib.util.module_from_spec(spec)
spec.loader.exec_module(analysis)


def test_delayed_relative_imports_and_type_guard_else():
    result = analysis.measure({
        'src/factorlab/first/__init__.py': 'from . import entry\n',
        'src/factorlab/first/entry.py': (
            'from typing import TYPE_CHECKING\n'
            'if TYPE_CHECKING:\n    from ..second import types\n'
            'else:\n    from ..second import runtime\n'
            'def f():\n    from ..second.runtime import value\n'),
        'src/factorlab/second/types.py': '',
        'src/factorlab/second/runtime.py': 'from ..first import entry\n',
    })
    assert ('factorlab.first.entry', 'factorlab.second.types') in result['type_only_edges']
    assert ('factorlab.first.entry', 'factorlab.second.types') not in result['runtime_edges']
    assert ('factorlab.first.entry', 'factorlab.second.runtime') in result['runtime_edges']
    assert result['module_scc'] == [['factorlab.first.entry', 'factorlab.second.runtime']]
    assert result['package_scc'] == [['factorlab.first', 'factorlab.second']]
