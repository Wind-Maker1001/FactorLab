"""Execution restrictions and missing-data boundaries for the capital replay."""
from decimal import Decimal as D
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from factorlab.research.capital_execution import converted_delta


def test_fractional_long_sale_does_not_open_fractional_short():
    assert converted_delta(D('1.25'), D('-2.8'), mode='D', fractionable=True, day=True) == D('-2.25')
    assert converted_delta(D('-1'), D('1.3'), mode='D', fractionable=True, day=True) == D('1.3')
    assert converted_delta(D('0'), D('0.9'), mode='D', fractionable=False, day=True) == 0


def test_research_broker_rejects_cash_overcommit_before_fill(tmp_path):
    from datetime import datetime, timezone
    from factorlab.research.capital_execution import _PaperAdapter
    from factorlab.integrations.alpaca import models as alpaca_maintenance
    from factorlab.trading.contracts import Market, OrderIntent, OrderType, OrderStatus, Side
    from factorlab.trading.control import TradingController
    from factorlab.trading.paper import Instrument, PaperBroker, Quote
    from factorlab.trading.portfolio_risk import EquityMarginPolicy
    from factorlab.trading.storage import PaperStore

    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    policy = EquityMarginPolicy(D(100000), D(100000), D(100000), D('.5'), D('1.5'),
        D('.25'), D('.3'), allow_short=True, initial_margin_basis='broker_equity')
    broker = PaperBroker(Market.ALPACA_US_EQUITY, 'test', (Instrument('TEST', 'USD'),),
        {'USD': D(1000)}, fee_rate=D('.001'), equity_margin=policy,
        equity_maintenance=alpaca_maintenance)
    store = PaperStore(tmp_path / 'cash.sqlite')
    controller = TradingController(broker, store, clock=lambda: now)
    controller.quote(Quote('TEST', D(100), now))
    controller.reconcile()
    adapter = _PaperAdapter(controller)
    first = OrderIntent(Market.ALPACA_US_EQUITY, 'TEST', Side.BUY,
        OrderType.LIMIT, D(6), D(100), 'first')
    second = OrderIntent(Market.ALPACA_US_EQUITY, 'TEST', Side.BUY,
        OrderType.LIMIT, D(4), D(100), 'second')
    adapter.submit_order(first)
    rejected = adapter.submit_order(second)
    assert rejected.status == OrderStatus.REJECTED
    assert adapter.submit_order(second) == rejected
    controller.fill('first', D(6), D(100))
    assert controller.account().official_cash == D('399.4')
    store.close()


def test_coverage_rejects_missing_interior_quote_but_accepts_prelisting():
    path = Path(__file__).resolve().parents[2] / 'tools/research/replay_p17_capital.py'
    spec = importlib.util.spec_from_file_location('p17_capital_test_runner', path)
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    dates = pd.date_range('2019-01-01', periods=4)
    source = SimpleNamespace(benchmark=pd.Series(1., index=dates), bars={
        'ACTIVE': pd.DataFrame({'close': [1.] * 4}, index=dates),
        'PRELISTING': pd.DataFrame({'close': [float('nan')] * 4}, index=dates)})
    execution = SimpleNamespace(prices=lambda day, symbols, field: {
        symbol: D(1) for symbol in symbols if not (day == dates[2] and field == 'open')})
    runner.coverage(dates[1:2], source, execution, ['ACTIVE', 'PRELISTING'])
    with pytest.raises(ValueError, match='missing raw open'):
        runner.coverage(dates[1:], source, execution, ['ACTIVE', 'PRELISTING'])
