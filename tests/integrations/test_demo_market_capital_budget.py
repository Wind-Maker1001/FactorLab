from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D
import json
from types import SimpleNamespace

import pytest

from factorlab.integrations.binance_futures_trading.demo_runtime import DemoRuntime, now
from factorlab.integrations.binance_futures_trading.protocol import SafetyBlocked
from factorlab.integrations.binance_futures_trading.rules import order_parameters
from factorlab.trading.contracts import Market, OrderIntent, OrderType, Side


def test_market_capital_reference_is_local_and_durable(tmp_path):
    runtime = DemoRuntime(tmp_path)
    binding = dict(account_id='demo', configuration={}, instance_id='alpha')
    facts = SimpleNamespace(usdt=lambda: dict(walletBalance=D(1000), unrealizedProfit=D(0)))
    plan = SimpleNamespace(account_id='demo', symbol='A', expires_at=now() + timedelta(minutes=5))
    entry = OrderIntent(Market.BINANCE_USDM, 'A', Side.SELL, OrderType.MARKET, D(1), None, 'short')
    parameters = order_parameters(entry)
    try:
        runtime.start_continuous(binding, opening_equity=D(1000), stop_epoch=runtime.stop_epoch(),
                                 total_orders=2, total_notional=D(20))
        with pytest.raises(SafetyBlocked, match='capital reference'):
            runtime.reserve_instance(binding, 'POST', parameters, plan, intent=entry, facts=facts,
                                     exit_reservation=('close', D(10)))
        runtime.reserve_instance(binding, 'POST', parameters, plan, intent=entry, facts=facts,
                                 exit_reservation=('close', D(10)), reservation_price=D(10))
        assert 'price' not in parameters
        assert 'capital_reference_price' not in parameters
        saved = json.loads(runtime.db.execute('SELECT parameters FROM dispatches').fetchone()[0])
        assert 'price' not in saved
        assert saved['capital_reference_price'] == '10'
        runtime.close()
        runtime = DemoRuntime(tmp_path)
        assert runtime.consumption(None) == dict(posts=1, submitted_notional='10')
        close = replace(entry, client_order_id='close', side=Side.BUY, reduce_only=True)
        runtime.reserve_instance(binding, 'POST', order_parameters(close), plan, intent=close,
                                 facts=facts, reservation_price=D(10))
        assert runtime.consumption(None) == dict(posts=2, submitted_notional='20')
        assert runtime.db.execute('SELECT count(*) FROM exit_budget_reservations').fetchone()[0] == 0
    finally:
        runtime.close()
