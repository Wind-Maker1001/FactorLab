"""Depth-limited full-basket capacity: no extrapolation beyond observed asks."""
from decimal import Decimal, ROUND_FLOOR

from .economics import evaluate
from .fees import order_fee, rule_at

D = Decimal
CAPITAL_SIZES = (100, 1000, 10000, 100000, 1000000)
LATENCIES_MS = (0, 50, 100, 250, 500, 1000, 5000, 60000)


def sweep(levels, quantity):
    remaining, fills = quantity, []
    for price, available in sorted(levels):
        take = min(remaining, available)
        if take:
            fills.append((take, price))
            remaining -= take
        if not remaining:
            break
    return fills, remaining


def capacity(matrix, relation, books, fee_rules, *, at, budgets, steps, evidence_level='B',
             cost_fx=None, payout_fx=None):
    """Evaluate a finite set of actual depth breakpoints under platform budgets.

    books maps leg_id to [(price,quantity)]. budgets is platform-local cash in
    the leg currency. Breakpoints are bounded by displayed quantities and a
    common basket lot (all leg steps must divide it). Capacity here is sampled
    full-basket capacity, not a claim of continuous optimal sizing.
    """
    legs = matrix['legs']
    unit = max(steps.values())
    if any(unit % step for step in steps.values()):
        raise ValueError('basket steps need a common divisible lot')
    quantities = {unit}
    maximum = min(sum((q for _, q in books[leg['leg_id']]), D(0)) for leg in legs)
    quantities.add((maximum / unit).to_integral_value(rounding=ROUND_FLOOR) * unit)
    for leg in legs:
        cumulative = D(0)
        for _, size in sorted(books[leg['leg_id']]):
            cumulative += size
            quantities.add((min(cumulative, maximum) / unit).to_integral_value(rounding=ROUND_FLOOR) * unit)
    rows = []
    for quantity in sorted(q for q in quantities if 0 < q <= maximum):
        prices, fees, costs = {}, {}, {}
        for leg in legs:
            key = leg['leg_id']
            fills, residual = sweep(books[key], quantity)
            if residual:
                raise ValueError('depth breakpoint exceeds available basket')
            notional = sum((q * p for q, p in fills), D(0))
            prices[key] = notional / quantity
            fees[key] = order_fee(rule_at(fee_rules, leg['platform'], at), fills)
            costs[leg['platform']] = costs.get(leg['platform'], D(0)) + notional + fees[key]
        result = evaluate(matrix, {leg['leg_id']: quantity for leg in legs}, prices, fees,
                          evidence_level=evidence_level, relation=relation,
                          cost_fx=cost_fx, payout_fx=payout_fx)
        funded = all(cost <= budgets[platform] for platform, cost in costs.items())
        rows.append(dict(quantity=quantity, costs_by_platform=costs, funded=funded,
                         total_cost=result.total_cost, minimum_payout=result.minimum_payout,
                         net_edge=result.net_edge,
                         positive=funded and result.net_edge is not None and result.net_edge > 0))
    return dict(displayed_basket_depth=maximum, evaluated_breakpoints=rows,
                maximum_sampled_profitable_quantity=max((r['quantity'] for r in rows if r['positive']), default=D(0)),
                extrapolated=False)


def unavailable_curves(reason):
    """Unknown depth is not observed zero capacity or observed zero return."""
    return [dict(capital_usd=size, capacity=None, net_profit=None, utilization=None,
                 status='NOT_IDENTIFIABLE', reason=reason) for size in CAPITAL_SIZES]
