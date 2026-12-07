"""Target calculations only; settlement, lots and orders belong to V2 adapters."""
from decimal import Decimal, ROUND_DOWN, localcontext


def _within_gross(weights, limit):
    """Allocate rounding residuals in declared order without exceeding the cap."""
    remaining = limit
    result = {}
    values = [limit, *weights.values()]
    with localcontext() as context:
        context.prec = max(1, max(value.adjusted() for value in values)
                           - min(value.as_tuple().exponent for value in values) + 2)
        context.rounding = ROUND_DOWN
        for symbol, weight in weights.items():
            result[symbol] = min(weight, remaining)
            remaining -= result[symbol]
    rounded_total = sum(result.values(), Decimal(0))
    if rounded_total > limit:
        excess = rounded_total - limit
        for symbol in reversed(result):
            reduction = min(result[symbol], excess)
            result[symbol] -= reduction
            excess -= reduction
            if not excess:
                break
    return result


def allocate_weights(universe, selected, *, gross=Decimal('1'), method='equal', scores=None):
    """Return a complete long-only target map, including explicit zero exits.

    Equal allocation reuses the existing portfolio helper. Score allocation uses
    nonnegative selected signal magnitudes, not expected-return calibration.
    """
    from factorlab.portfolio.weights import equal_weights
    gross = Decimal(str(gross))
    if not gross.is_finite() or not 0 <= gross <= 1:
        raise ValueError('gross must lie in [0,1]')
    if not set(selected).issubset(universe):
        raise ValueError('selected symbols must belong to the tradable universe')
    weights = dict.fromkeys(universe, Decimal(0))
    if method == 'equal':
        allocation = {symbol: Decimal(str(weight)) for symbol, weight in equal_weights(selected).items()}
    elif method == 'score':
        magnitudes = {symbol: abs(Decimal(str(scores[symbol]))) for symbol in selected}
        if any(not value.is_finite() for value in magnitudes.values()):
            raise ValueError('finite allocation scores required')
        total = sum(magnitudes.values(), Decimal(0))
        if magnitudes and total == 0:
            raise ValueError('score allocation needs positive total magnitude')
        allocation = {symbol: value / total for symbol, value in magnitudes.items()}
    else:
        raise ValueError('unsupported allocation method')
    weights.update({symbol: gross * weight for symbol, weight in allocation.items()})
    return _within_gross(weights, gross)


def risk_overlay(weights, *, gross_cap, per_name_cap=Decimal('1'), scale=Decimal('1')):
    """Shrink desired long-only holdings, never redistribute capped exposure."""
    gross_cap, per_name_cap, scale = map(lambda value: Decimal(str(value)),
                                         (gross_cap, per_name_cap, scale))
    if any(not value.is_finite() or not 0 <= value <= 1
           for value in (gross_cap, per_name_cap, scale)):
        raise ValueError('risk limits must lie in [0,1]')
    values = {symbol: Decimal(str(value)) for symbol, value in weights.items()}
    if any(not value.is_finite() or value < 0 for value in values.values()):
        raise ValueError('finite nonnegative target weights required')
    capped = {symbol: min(value * scale, per_name_cap) for symbol, value in values.items()}
    gross = sum(capped.values(), Decimal(0))
    ratio = min(Decimal(1), gross_cap / gross) if gross else Decimal(1)
    return _within_gross({symbol: value * ratio for symbol, value in capped.items()}, gross_cap)


def rebalance_due(session, last_session, *, every, current, desired, band=Decimal(0), hard_risk=False):
    """Decide on session cadence/band; an explicit hard-risk reduction always wins.

    ``current`` must be causal current weights, not the previous desired targets.
    The caller owns both the session counter and last rebalance in JSON state.
    """
    band = Decimal(str(band))
    if type(every) is not int or every < 1 or not band.is_finite() or band < 0:
        raise ValueError('positive cadence and nonnegative finite band required')
    if hard_risk:
        return True
    return (last_session is None or session - last_session >= every) and any(
        abs(Decimal(str(desired[symbol])) - Decimal(str(current.get(symbol, 0)))) > band
        for symbol in desired)
