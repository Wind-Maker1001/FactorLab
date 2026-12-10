"""Synthetic quantity and accounting contracts shared by target consumers."""
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from factorlab.backtest.execution import AShareExecutionBacktester, ExecutionBacktestConfig, OrderSizeRule
from factorlab.backtest.fees import FeeRule, FeeSchedule
from factorlab.backtest.target import run_target_positions
from tests.research.test_dual_ma import case
from factorlab.strategies.dual_ma import run_software_backtest
from factorlab.errors import ConfigurationError


@pytest.mark.parametrize('symbol,lot,override,expected', [
    ('600001.SH', 1000, None, OrderSizeRule(1000, 1000)),
    ('688001.SH', 100, None, OrderSizeRule(200, 1)),
    ('688001.SH', 1000, None, OrderSizeRule(1000, 1000)),
    ('600001.SH', 1000, OrderSizeRule(200, 200), OrderSizeRule(200, 200)),
    ('688001.SH', 1000, OrderSizeRule(201, 3), OrderSizeRule(201, 3)),
])
def test_entry_rule_priority_without_changing_formal_contract(symbol, lot, override, expected):
    config = ExecutionBacktestConfig(board_lot=lot)
    if override:
        config = replace(config, target_order_sizes={**config.target_order_sizes, symbol: override})
    engine = AShareExecutionBacktester(config)
    assert engine._size_rule(symbol, entry_exit=True) == expected
    assert engine._size_rule(symbol) == (override or config.target_order_sizes['star' if symbol.startswith('688') else 'main'])


@pytest.mark.parametrize('symbol,lot,override', [
    ('688001.SH', 150, None),
    ('688001.SH', 1000, OrderSizeRule(100, 1)),
    ('600001.SH', 1000, OrderSizeRule(200, 30)),
    ('600001.SH', 150, None),
])
def test_invalid_market_lattice_rejected(symbol, lot, override):
    config = ExecutionBacktestConfig(board_lot=lot)
    if override:
        config = replace(config, target_order_sizes={**config.target_order_sizes, symbol: override})
    with pytest.raises(ConfigurationError, match='market minimum/increment'):
        AShareExecutionBacktester(config)._size_rule(symbol, entry_exit=True)


def test_board_override_is_not_silently_discarded():
    config = ExecutionBacktestConfig(target_order_sizes={'main': OrderSizeRule(200, 200)})
    assert AShareExecutionBacktester(config)._size_rule('600001.SH', entry_exit=True) == OrderSizeRule(200, 200)
    with pytest.raises(ConfigurationError, match='conflicting board_lot'):
        AShareExecutionBacktester(replace(config, board_lot=1000))._size_rule('600001.SH', entry_exit=True)


@pytest.mark.parametrize('cash,expected', [(1500., 0), (25000., 2000)])
def test_actual_dual_ma_custom_lot(cash, expected):
    bars, dates, config = case(initial_cash=cash, board_lot=1000)
    result = run_software_backtest(bars, dates, config)
    for name in ('strategy', 'benchmark'):
        trades = result[name]['trades']
        assert trades.executed_shares.tolist() == ([expected, expected] if expected and name == 'strategy'
                                                   else [expected] if expected else [])
        nav = result[name]['nav']
        np.testing.assert_allclose(nav.portfolio_value, nav.cash + nav.shares * nav.mark_price)
        np.testing.assert_allclose(nav.strategy_nav, nav.portfolio_value / cash)


@pytest.mark.parametrize('cash,expected', [(1500., 0), (25000., 2000)])
def test_actual_technical_custom_lot(cash, expected):
    from factorlab.strategies.technical import MACDConfig
    from factorlab.strategies.technical_research import run_technical_backtest
    from tests.research.test_technical_strategies import fixture
    bars, dates, config = fixture(MACDConfig(fast=2, slow=3, signal_window=2, board_lot=1000),
                                  [10, 10, 10, 10, 12, 10, 8, 12], 4)
    result = run_technical_backtest(bars, dates, replace(config, initial_cash=cash))
    for name in ('strategy', 'benchmark'):
        shares = result[name]['trades'].executed_shares
        assert shares.tolist() == ([expected, expected] if expected and name == 'strategy'
                                   else [expected] if expected else [])


@pytest.mark.parametrize('symbol,cash,override,expected', [
    ('688001.SH', 1500., None, 0),
    ('688001.SH', 2500., None, 250),
    ('600001.SH', 1500., None, 100),
    ('688001.SH', 2500., OrderSizeRule(200, 30), 230),
    ('688001.SH', 1500., OrderSizeRule(200, 30), 0),
])
@pytest.mark.parametrize('commission', [0., 10.])
def test_entry_hold_exit_matches_formal_rules_and_cash(symbol, cash, override, expected, commission):
    dates = pd.bdate_range('2025-03-03', periods=5)
    bars = pd.DataFrame(dict(date=dates, symbol=symbol, raw_open=10., raw_close=10.,
                             volume=100000., trade_status=1, is_st=0))
    targets = pd.DataFrame(dict(date=dates, symbol=symbol,
                                target_weight=[1., .1, 0., np.nan, np.nan]))
    config = ExecutionBacktestConfig(initial_cash=cash, minimum_cross_section=1)
    if override:
        config = replace(config, board_lot=1000,
                         target_order_sizes={**config.target_order_sizes, symbol: override})
    rule = config.target_order_sizes.get(symbol, config.target_order_sizes['star' if symbol.startswith('688') else 'main'])
    fees = FeeSchedule([FeeRule('2000-01-01', commission_bps=commission,
                               minimum_commission_cny=0, slippage_bps=0)])
    # Independently search the legal share lattice including the fee budget.
    legal = [q for q in range(rule.minimum, int(cash / 10) + 1, rule.increment)
             if q * 10 * (1 + commission / 10000) <= cash]
    quantity = max(legal, default=0)
    if commission == 0:
        assert quantity == expected
    adapter = run_target_positions(targets, bars, dates, config, fees)
    formal = AShareExecutionBacktester(config, fees).run_target_weights(
        targets.iloc[:1], bars, pd.DataFrame(dict(date=dates, adj_open=10., adj_close=10.)))
    assert formal.trades.executed_shares.tolist() == ([quantity] if quantity else [])
    assert adapter['trades'].executed_shares.tolist() == ([quantity, quantity] if quantity else [])
    # Positive targets do not reduce existing inventory; zero closes even odd lots.
    assert adapter['nav'].shares.tolist() == [0, quantity, quantity, 0, 0]
    fee = quantity * 10 * commission / 10000
    np.testing.assert_allclose(adapter['nav'].cash,
        [cash, cash - quantity * 10 - fee, cash - quantity * 10 - fee, cash - 2 * fee, cash - 2 * fee])
    np.testing.assert_allclose(adapter['nav'].portfolio_value,
        [cash, cash - fee, cash - fee, cash - 2 * fee, cash - 2 * fee])
    np.testing.assert_allclose(adapter['nav'].strategy_nav, adapter['nav'].portfolio_value / cash)
    assert adapter['trades'].transaction_cost.sum() == pytest.approx(2 * fee)
    if not quantity:
        assert set(adapter['rejections'].reason) <= {'cash_constraint'}
        assert adapter['rejections'].requested_shares.eq(rule.minimum).all()


@pytest.mark.parametrize('cash,expected', [(1500., 0), (2500., 249)])
def test_dual_ma_strategy_and_benchmark_use_star_rule(cash, expected):
    bars, dates, config = case(symbol='688001.SH', initial_cash=cash)
    dates = dates + pd.DateOffset(years=7)
    bars['date'] = dates
    config = replace(config, start=str(dates[3].date()), end=str(dates[-1].date()))
    result = run_software_backtest(bars, dates, config)
    for name in ('strategy', 'benchmark'):
        leg = result[name]
        assert leg['trades'].executed_shares.tolist() == ([expected, expected] if name == 'strategy' and expected
                                                        else [expected] if expected else [])
        assert (leg['nav'].cash >= 0).all()
        np.testing.assert_allclose(leg['nav'].portfolio_value,
                                   leg['nav'].cash + leg['nav'].shares * leg['nav'].mark_price)
