"""Explicit passive-control execution rules for synthetic regression paths."""
from factorlab.experiments.grid_paper import (partition_control_orders,
    simulate_passive_control, passive_control_stats)
from factorlab.trading.fifo import fifo_control


def chunks(quantity, limit):
    return partition_control_orders(quantity, limit, step='.01', minimum_notional=5, maximum_order='.1')


def simulate(bars, *, fee_bps=4, slip_bps=6, quantity=None, targets=None):
    return simulate_passive_control(bars, capital=1000, step='.01', minimum_notional=5,
        maximum_order='.1', maximum_inventory=1, participation='.01', fee_bps=fee_bps,
        slip_bps=slip_bps, quantity=quantity, targets=targets)


def stats(nav, fills):
    return passive_control_stats(nav, fills, capital=1000, annualization_periods=8760)
