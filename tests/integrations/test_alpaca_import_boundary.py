"""SYNTHETIC_TEST_ONLY: no network or persistent account state."""
import subprocess
import sys

import pytest


@pytest.mark.parametrize('suffix', ['', '.models', '.strategy_execution', '.benchmark_data'])
def test_public_import(suffix):
    subprocess.run([sys.executable, '-c', '''
import importlib, sys
root = 'factorlab.integrations.alpaca'
importlib.import_module(root + sys.argv[1])
from factorlab.integrations.alpaca import AlpacaAccount
from factorlab.integrations.alpaca.models import AlpacaAccount as account
assert account is AlpacaAccount
for name in ('adapter', 'http', 'storage', 'cloud_runtime', 'disaster_recovery',
             'strategy_runtime', 'corporate_actions'):
    prefix = root + '.' + name
    assert not any(m == prefix or m.startswith(prefix + '.') for m in sys.modules), prefix
''', suffix], check=True)


def test_public_exports():
    from factorlab.integrations import alpaca
    from factorlab.integrations.alpaca import AlpacaAdapter, PaperHTTP, AlpacaStore
    from factorlab.integrations.alpaca import adapter, http, models, storage
    from factorlab.integrations.binance_futures_trading.adapter import FuturesAdapter
    from factorlab.integrations.binance_futures_trading.demo_runtime import grid_deployment_id
    from factorlab.strategies import grid

    assert grid_deployment_id is grid.grid_deployment_id
    assert FuturesAdapter.__name__ == 'FuturesAdapter'
    assert AlpacaAdapter is adapter.AlpacaAdapter
    assert set(alpaca.__all__) <= set(dir(alpaca))
    for name in alpaca.__all__:
        owner = next(m for m in (models, storage, http, adapter) if hasattr(m, name))
        assert getattr(alpaca, name) is getattr(owner, name)
    with pytest.raises(AttributeError):
        getattr(alpaca, 'unknown_export')
    PaperHTTP(alpaca.AlpacaConfig('SYNTHETIC_TEST_ONLY', 'SYNTHETIC_TEST_ONLY'))
    store = AlpacaStore(':memory:')
    store.db.close()


def test_preparation_contract():
    from datetime import datetime, timezone
    import pandas as pd
    from factorlab.errors import PreparationIncomplete
    from factorlab.integrations.alpaca.benchmark_data import YahooSP500TRProvider
    from factorlab.integrations.alpaca.corporate_actions import PreparationIncomplete as Legacy

    assert Legacy is PreparationIncomplete
    assert Legacy.__bases__ == (RuntimeError,)
    provider = YahooSP500TRProvider(transport=lambda url, timeout: (503, {}))
    with pytest.raises(Legacy, match=r'BENCHMARK_HTTP_ERROR:\^SP500TR:503') as error:
        provider.history('^SP500TR', calendar=None, days=pd.DatetimeIndex(['2026-01-05']),
                         signal_cutoff=datetime(2026, 1, 6, tzinfo=timezone.utc))
    assert isinstance(error.value, PreparationIncomplete)
