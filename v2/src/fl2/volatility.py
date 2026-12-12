"""Conditional variance in squared percentage points, one market session ahead."""
from dataclasses import dataclass
from math import fsum, isfinite


def next_variance(h, r, omega, alpha, beta):
    return omega + alpha * (r * r) + beta * h


def path(residuals, h, omega, alpha, beta):
    values = []
    for residual in residuals:
        h = next_variance(h, float(residual), omega, alpha, beta)
        values.append(h)
    return values


def filtered_path(residuals, h, omega, alpha, beta):
    import numpy as np
    from scipy.signal import lfilter

    drive = omega + alpha * np.square(residuals, dtype=np.float64)
    return lfilter([1.], [1., -beta], drive, zi=[beta * h])[0]


def ewma(returns):
    return path(returns[1:], returns[0] ** 2, 0., .06, .94)[-1]


@dataclass(frozen=True)
class FrozenVariance:
    observed_at: int
    previous: float
    residual: float
    omega: float
    alpha: float
    beta: float

    def forecast(self):
        h = next_variance(self.previous, self.residual, self.omega, self.alpha, self.beta)
        if not isfinite(h) or h <= 0:
            raise ValueError('invalid conditional variance')
        return h

    def advance(self, observed_at, residual):
        if observed_at <= self.observed_at:
            raise ValueError('daily observation already absorbed')
        return FrozenVariance(observed_at, self.forecast(), residual,
                              self.omega, self.alpha, self.beta)


def fixed_variance(returns):
    return 1.0


def mean_square_20(returns):
    if len(returns) < 20:
        raise ValueError('need 20 consecutive returns')
    return fsum(r * r for r in returns[-20:]) / 20
