"""Offline USD-M limit checks against a supplied observation, not dispatch authority."""
from decimal import Decimal as D

from .amounts import ledger_context
from .decisions import _integer
from .usdm import Futures


def _check(rules, symbol, qty, price, now, max_age_seconds):
    if not rules or not rules.get('source_version') or not _integer(rules.get('observed_at')):
        return 'UNKNOWN_RULES'
    if not 0 <= now - rules['observed_at'] <= max_age_seconds:
        return 'STALE_RULES'
    if rules.get('order_types') is None:
        return 'UNKNOWN_ORDER_TYPES'
    if 'LIMIT' not in rules.get('order_types'):
        return 'UNSUPPORTED_ORDER_TYPE'
    if rules.get('notional_coefficient') not in (None, D(1)):
        return 'CUSTOM_NOTIONAL_COEFFICIENT_UNVERIFIED'
    if rules.get('symbol') != symbol:
        return 'INSTRUMENT_MISMATCH'
    size = abs(qty) * Futures.unit
    filters = rules.get('filters') or {}
    lot = filters.get('LOT_SIZE')
    if not lot or any(lot.get(k) is None for k in ('minQty', 'maxQty', 'stepSize')):
        return 'UNKNOWN_QUANTITY_RULE'
    step = D(lot['stepSize'])
    if not D(lot['minQty']) <= size <= D(lot['maxQty']) or (step and size % step):
        return 'QUANTITY_FILTER'
    bounds = filters.get('PRICE_FILTER')
    if not bounds or any(bounds.get(k) is None for k in ('minPrice', 'maxPrice', 'tickSize')):
        return 'UNKNOWN_PRICE_RULE'
    low, high, tick = (D(bounds[k]) for k in ('minPrice', 'maxPrice', 'tickSize'))
    if (low and price < low) or (high and price > high) or (tick and price % tick):
        return 'PRICE_FILTER'
    minimum = filters.get('MIN_NOTIONAL')
    if not minimum or minimum.get('notional') is None:
        return 'UNKNOWN_NOTIONAL_RULE'
    return None


@ledger_context()
def preflight(pool, owner, symbol, qty, limit, *, now, rules, max_age_seconds, replacing=None):
    """Check proposed signed lots using a snapshot dict and UTC epoch seconds.

    now and observed_at must be exact whole UTC seconds. Never truncate or round
    subsecond observations: doing so can hide future or expired evidence.
    replacing identifies a comparison only. original_order_reserved covers all
    owners of the remaining order, not this owner's share. Nothing is released;
    even a successful check grants no cancel, replacement or dispatch authority.
    """
    if pool.market is not Futures:
        raise ValueError('expected USD-M pool')
    if not _integer(now) or not _integer(max_age_seconds) or max_age_seconds < 0:
        raise ValueError('expected integer time and nonnegative age in seconds')
    rules = rules or {}
    result = dict(symbol=symbol, checked_at=now, source_version=rules.get('source_version'),
                  observed_at=rules.get('observed_at'), replacing=replacing)
    if replacing is not None:
        old = pool.pending[replacing]
        if old['symbol'] != symbol or owner not in old['owners'] or old['qty'] * qty < 0:
            raise ValueError('replacement does not match commitment')
        result.update(original_order_reserved=pool.reservation(old), released=D(0),
                      replacement_authorized=False)
    price = pool.validate_intent(qty, limit)
    reason = _check(rules, symbol, qty, price, now, max_age_seconds)
    if reason is None:
        order, reason = pool.independent(owner, symbol, qty, price, pool.available, 'GTC', None, None, [])
        if order:
            result['reduce_only'] = order['reduce_only']
            notional = abs(order['qty']) * pool.market.unit * price
            if not order['reduce_only'] and notional < D(rules['filters']['MIN_NOTIONAL']['notional']):
                reason = 'MIN_NOTIONAL'
            else:
                result['proposed_reserved'] = pool.reservation(order)
    return dict(result, reason=reason)
