"""Calendar and origin-inclusive risk checks for supplemental comparisons."""
import importlib.util
from pathlib import Path

import pytest


_PATH = Path(__file__).resolve().parents[2] / 'tools/research/compare_p11_03_benchmarks.py'
_SPEC = importlib.util.spec_from_file_location('p11_benchmark_comparison', _PATH)
_MODULE = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MODULE)


def test_origin_loss_is_included_in_drawdown():
    result = _MODULE.return_metrics([-.1, .05])
    assert result['max_drawdown'] == pytest.approx(.1)
    assert result['net_return'] == pytest.approx(-.055)
