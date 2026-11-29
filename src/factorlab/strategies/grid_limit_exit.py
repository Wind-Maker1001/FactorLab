"""Exchange-filtered F11 sizing shared by native grid execution paths."""
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR

from factorlab.integrations.binance_futures_trading.rules import common_step


def plan_limit_exit(grid, inventory, book, filters, *, quote, max_quantity, max_notional):
    """Return a legal exit chunk without leaving an avoidable subminimum remainder."""
    zero = Decimal(0)
    price_filter = filters.get('PRICE_FILTER') or {}
    tick = Decimal(price_filter['tickSize'])
    if tick <= 0:
        return None, None, 'EXIT_PRICE_FILTER'
    tick = common_step(tick, grid.rules.tick_size)
    price = (book['bidPrice'] / tick).to_integral_value(rounding=ROUND_FLOOR) * tick
    min_price = Decimal(price_filter['minPrice']) if price_filter.get('minPrice') is not None else zero
    max_price = Decimal(price_filter['maxPrice']) if price_filter.get('maxPrice') is not None else zero
    if (price <= 0 or price < Decimal(str(grid.config.minimum_price))
            or min_price and price < min_price or max_price and price > max_price or price % tick):
        return None, None, 'EXIT_PRICE_FILTER'
    lot = filters.get('LOT_SIZE') or {}
    step = common_step(Decimal(lot['stepSize']), grid.rules.step_size)
    min_qty = max(grid.rules.min_quantity, Decimal(lot['minQty']))
    max_qty = min(max_quantity, Decimal(lot['maxQty']))
    min_notional = max(grid.rules.min_notional, Decimal(filters['MIN_NOTIONAL']['notional']))
    available_qty = (inventory / step).to_integral_value(rounding=ROUND_FLOOR) * step
    if available_qty <= 0 or available_qty < min_qty:
        return None, None, 'EXIT_MIN_QUANTITY'
    if available_qty * price < min_notional:
        return None, None, 'EXIT_MIN_NOTIONAL'
    quote_price = max(price, book['askPrice'], quote)
    max_by_notional = (max_notional / quote_price / step).to_integral_value(rounding=ROUND_FLOOR) * step
    cap = min(max_qty, max_by_notional)
    if available_qty <= cap:
        quantity = available_qty
    else:
        minimum = (max(min_qty, min_notional / price) / step).to_integral_value(rounding=ROUND_CEILING) * step
        if cap < minimum:
            return None, None, 'EXIT_MAX_NOTIONAL' if max_by_notional < minimum else 'EXIT_MAX_QUANTITY'
        chunks = (available_qty / cap).to_integral_value(rounding=ROUND_CEILING)
        quantity = (min(cap, available_qty - (chunks - 1) * minimum) / step).to_integral_value(rounding=ROUND_FLOOR) * step
        if quantity < minimum:
            return None, None, 'EXIT_MAX_NOTIONAL'
    if quantity <= 0 or quantity > inventory or quantity < min_qty or quantity > max_qty:
        return None, None, 'EXIT_MIN_QUANTITY'
    if quantity * price < min_notional:
        return None, None, 'EXIT_MIN_NOTIONAL'
    if quantity * quote_price > max_notional:
        return None, None, 'EXIT_MAX_NOTIONAL'
    return price, quantity, None
