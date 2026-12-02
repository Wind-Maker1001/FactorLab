from contextlib import closing
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from factorlab.integrations.binance_futures_trading.demo_instance_host import DemoInstanceHost
from factorlab.integrations.binance_futures_trading.protocol import SafetyBlocked
from factorlab.trading.portfolio_execution import PortfolioStore


def test_host_uses_current_authorization_without_rewriting_fresh_baseline(tmp_path):
    with closing(PortfolioStore(tmp_path / 'portfolio.sqlite3')) as store:
        store.capital_policy.configure(account_id='demo', currency='USDT', budget=D(20), fee_rate=D('.001'))
        store.db.execute('INSERT INTO portfolio_allocations VALUES(?,?,?,?,?)', ('demo', 'one', 'one', '30', '30'))
        host = DemoInstanceHost.__new__(DemoInstanceHost)
        host.owner = SimpleNamespace(execution=SimpleNamespace(executor=SimpleNamespace(store=store)))
        host.session = SimpleNamespace(adapter=SimpleNamespace(account_id='demo'))
        host.fresh_capital = {'declaration': {'capital': D(20)}}
        host.registry = SimpleNamespace(instances=lambda: [])
        host.controllers = {}
        with pytest.raises(SafetyBlocked, match='authorized account capital'):
            host.refresh()
        store.capital_policy.amend_budget(account_id='demo', event_id='approved', expected_budget=D(20), budget=D(30))
        host.refresh()
        assert host.session.shared_account
        assert host.fresh_capital['declaration']['capital'] == D(20)
