"""Grid runtime owners must load independently of historical experiment tooling."""
import os
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.parametrize('module', [
    'factorlab.strategies.grid_adaptive',
    'factorlab.strategies.grid_restore',
    'factorlab.strategies.adaptive_grid_v2',
    'factorlab.strategies.binance_usdm.funding_sensitive_grid',
    'factorlab.strategies.binance_usdm.vol_adaptive_grid',
    'factorlab.integrations.binance_futures_trading.demo_strategy_context',
    'factorlab.integrations.binance_futures_trading.demo_portfolio_consumer',
    'factorlab.integrations.binance_futures_trading.receipts',
    'factorlab.trading.fifo',
])
def test_runtime_import_does_not_load_research_or_acceptance(module):
    source = Path(__file__).resolve().parents[2] / 'src'
    script = '''
import importlib
import importlib.abc
import sys

class RuntimeBoundary(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if (fullname == 'factorlab.experiments'
                or fullname.startswith('factorlab.experiments.')
                or fullname.endswith('.demo_fill_acceptance')):
            raise AssertionError('runtime loaded historical tooling: ' + fullname)

sys.meta_path.insert(0, RuntimeBoundary())
importlib.import_module(sys.argv[1])
'''
    subprocess.run([sys.executable, '-c', script, module], check=True,
                   env=dict(os.environ, PYTHONPATH=str(source)), capture_output=True, text=True)
