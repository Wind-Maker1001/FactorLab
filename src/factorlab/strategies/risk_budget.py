"""Completed-session risk budgets and signed portfolio target aggregation."""
from dataclasses import dataclass, field

import numpy as np


def box_project(weights, lower=.12, upper=.48):
    """Project capital weights onto the bounded unit simplex."""
    weights = np.asarray(weights, dtype=float)
    if weights.ndim != 1 or not len(weights) or not np.isfinite(weights).all():
        raise ValueError('finite nonempty capital weights required')
    if not np.isfinite([lower, upper]).all() or not 0 <= lower <= upper <= 1:
        raise ValueError('capital bounds must satisfy 0 <= lower <= upper <= 1')
    if len(weights) * lower > 1 or len(weights) * upper < 1:
        raise ValueError('capital bounds have no unit-simplex solution')
    lo, hi = float(weights.min() - upper), float(weights.max() - lower)
    for _ in range(48):
        mid = (lo + hi) / 2
        if np.clip(weights - mid, lower, upper).sum() > 1:
            lo = mid
        else:
            hi = mid
    return np.clip(weights - (lo + hi) / 2, lower, upper)


def risk_budget(history):
    """Compute the delivered covariance/return-tilted capital allocation."""
    from scipy.optimize import minimize

    returns = np.asarray(history, dtype=float)
    sample = np.cov(returns, rowvar=False) * 252
    covariance = .65 * sample + .35 * np.diag(np.diag(sample))
    covariance += np.diag(np.maximum(.075 ** 2 - np.diag(covariance), 0.))
    downside = np.sqrt(np.diag(covariance))
    recent = np.clip(np.log1p(returns[-63:]).mean(axis=0) * 252 / downside, -1.25, 1.25)
    target = np.exp(.18 * recent)
    target /= target.sum()
    optimum = minimize(
        lambda x: .5 * x @ covariance @ x - target @ np.log(x),
        1 / downside, jac=lambda x: covariance @ x - target / x,
        method='L-BFGS-B', bounds=[(1e-4, 100.)] * len(target),
        options={'ftol': 1e-12, 'gtol': 1e-9})
    if not optimum.success:
        raise RuntimeError(optimum.message)
    weights = optimum.x / optimum.x.sum()
    return box_project(.82 * weights + .18 / len(weights))


@dataclass
class BudgetState:
    """Bounded completed-session history; updates occur only on decision events."""
    sleeves: tuple[str, ...]
    method: str
    weights: list[float] = field(default_factory=list)
    history: list[dict] = field(default_factory=list)
    month: str | None = None
    information_date: str | None = None

    def __post_init__(self):
        if self.method not in {'equal', 'dynamic'}:
            raise ValueError('unknown budget method')
        if not self.sleeves or len(set(self.sleeves)) != len(self.sleeves):
            raise ValueError('nonempty unique sleeves required')
        if self.method == 'dynamic' and not len(self.sleeves) * .12 <= 1 <= len(self.sleeves) * .48:
            raise ValueError('dynamic sleeve count has no bounded capital allocation')
        if not self.weights:
            self.weights = [1 / len(self.sleeves)] * len(self.sleeves)
        values = np.asarray(self.weights, dtype=float)
        if (values.shape != (len(self.sleeves),) or not np.isfinite(values).all()
                or (values < 0).any() or not np.isclose(values.sum(), 1., rtol=0., atol=1e-12)):
            raise ValueError('capital weights must be finite, nonnegative and sum to one')
        if self.method == 'dynamic' and ((values < .12).any() or (values > .48).any()):
            raise ValueError('dynamic capital weights must satisfy sleeve bounds')

    def append(self, day, returns):
        """Append one aligned, completed trading session."""
        if self.history and day <= self.history[-1]['date']:
            raise ValueError('completed return dates must increase')
        values = [float(returns[s]) for s in self.sleeves]
        if not np.isfinite(values).all() or min(values) <= -1:
            raise ValueError('finite solvent shadow returns required')
        self.history.append(dict(date=day, returns=values))
        self.history = self.history[-126:]

    def update(self, signal_date):
        """Call at a non-liquidation portfolio rebalance, after closing the signal day."""
        if self.history and self.history[-1]['date'] > signal_date:
            raise ValueError('budget history extends beyond signal cutoff')
        month = signal_date[:7]
        if self.method == 'dynamic' and len(self.history) >= 63 and month != self.month:
            new = risk_budget([row['returns'] for row in self.history])
            self.weights = (.55 * np.asarray(self.weights) + .45 * new).tolist()
            self.month = month
            self.information_date = self.history[-1]['date']
        return dict(zip(self.sleeves, self.weights))


def combine_targets(targets, budgets, symbols, *, leveraged_symbol='TQQQ',
                    short_cap=.20, long_cap=.35, gross_cap=1.65, effective_cap=1.90):
    """Net signed sleeves, retain the capped short book, then scale long exposure.

    Capital budgets sum to one; target exposure may retain cash. All risk limits
    are upper bounds. The short book is first constrained by all applicable
    limits so that the remaining long-exposure domain is nonnegative.
    """
    if (not budgets or not symbols or len(set(symbols)) != len(symbols)
            or leveraged_symbol not in symbols):
        raise ValueError('unique symbols including the leveraged symbol and budgets required')
    limits = np.asarray([short_cap, long_cap, gross_cap, effective_cap], dtype=float)
    if not np.isfinite(limits).all() or (limits < 0).any():
        raise ValueError('finite nonnegative risk limits required')
    cube = np.asarray([[targets[s].get(symbol, 0.) for symbol in symbols] for s in budgets], dtype=float)
    weights = np.asarray(list(budgets.values()), dtype=float)
    if (not np.isfinite(weights).all() or (weights < 0).any()
            or not np.isclose(weights.sum(), 1., rtol=0., atol=1e-12)):
        raise ValueError('capital budgets must be finite, nonnegative and sum to one')
    if not np.isfinite(cube).all():
        raise ValueError('finite signed sleeve targets required')
    raw = weights @ cube
    leveraged = symbols.index(leveraged_symbol)
    long, short = np.maximum(raw, 0.), np.maximum(-raw, 0.)
    short_gross = float(short.sum())
    short_effective = short_gross + 2 * short[leveraged]
    if short_gross:
        short *= min(1., short_cap / short_gross, gross_cap / short_gross,
                     effective_cap / short_effective)
    long = np.minimum(long, long_cap)
    # The constrained short book can exhaust a limit within rounding error.
    room = max(0., gross_cap - short.sum())
    effective_room = max(0., effective_cap - short.sum() - 2 * short[leveraged])
    long_gross = float(long.sum())
    scale = (min(1., room / long_gross,
                 effective_room / (long_gross + 2 * long[leveraged]))
             if long_gross else 1.)
    final = long * scale - short
    diagnostics = dict(pre_net_gross=float(weights @ np.abs(cube).sum(axis=1)),
                       raw_net_gross=float(np.abs(raw).sum()),
                       target_gross=float(np.abs(final).sum()),
                       target_effective=float(np.abs(final).sum() + 2 * abs(final[leveraged])))
    return dict(zip(symbols, final.tolist())), diagnostics
