"""Conditional variance in squared percentage points, one market session ahead."""
from math import fsum


def fixed_variance(returns):
    return 1.0


def mean_square_20(returns):
    if len(returns) < 20:
        raise ValueError('need 20 consecutive returns')
    return fsum(r * r for r in returns[-20:]) / 20
