"""Synthetic single-order configurations for execution adapter contracts."""
from decimal import Decimal as D, ROUND_CEILING, ROUND_FLOOR

from factorlab.strategies.grid import GridConfig
from factorlab.strategies.grid_execution import GridRules


def rules():
    return GridRules(quantity_unit=D('.04'), step_size=D('.01'), tick_size=D('.01'),
                     min_quantity=D('.01'), min_notional=D(5))


def config(price, rules, *, max_cash_committed, fee_rate, slippage):
    lower = (price * D('.99') / rules.tick_size).to_integral_value(rounding=ROUND_FLOOR) * rules.tick_size
    upper = (price * D('1.01') / rules.tick_size).to_integral_value(rounding=ROUND_CEILING) * rules.tick_size
    return GridConfig(mode='arithmetic', lower=float(lower), upper=float(upper), levels=1,
        initial_cash=10000, initial_inventory=0, initial_price=float(price), quantity=1,
        max_inventory=1, max_cash_committed=float(max_cash_committed), atr_window=3,
        atr_multiplier=1, rebuild_threshold=2, min_rebuild_interval=3, max_turnover=10,
        breakout='pause', max_drawdown=.99, minimum_price=.01, minimum_quantity=1,
        fee_bps=float(fee_rate * 10000), slippage_bps=float(slippage * 10000),
        order_ttl=100, center_rule='last_close', expiry_reseed_limit=0,
        expiry_reseed_interval=100)
