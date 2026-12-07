"""Pure score composition; dictionaries preserve the declared universe order."""
import math


def combine_scores(signals, coefficients):
    """Weighted sum on the intersection of available scores, never impute values."""
    if not signals or len(signals) != len(coefficients):
        raise ValueError('one coefficient per nonempty signal required')
    if not all(math.isfinite(value) for value in coefficients):
        raise ValueError('finite signal coefficients required')
    common = set.intersection(*(set(signal) for signal in signals))
    result = {}
    for symbol in signals[0]:
        if symbol in common:
            value = sum(weight * signal[symbol] for signal, weight in zip(signals, coefficients))
            if not math.isfinite(value):
                raise ValueError('nonfinite combined signal')
            result[symbol] = value
    return result


def eligible_symbols(symbols, *filters):
    """Intersect explicit eligibility maps with the declared tradable universe."""
    return [symbol for symbol in symbols if all(eligibility.get(symbol, False) for eligibility in filters)]


def rank_scores(scores, symbols, *, count, direction=1, threshold=None):
    """Select deterministic top scores; ties follow the declared symbol order.

    Direction reverses scores, not order-side authority. Negative scores never
    implicitly create short exposure. A threshold applies after direction.
    """
    if type(count) is not int or count < 1 or direction not in {-1, 1}:
        raise ValueError('positive count and direction +/-1 required')
    selected = []
    for symbol in symbols:
        if symbol not in scores:
            continue
        score = direction * scores[symbol]
        if not math.isfinite(score):
            raise ValueError('finite ranking scores required')
        if threshold is None or score >= threshold:
            selected.append((symbol, score))
    return [symbol for symbol, _ in sorted(selected, key=lambda item: -item[1])[:count]]
