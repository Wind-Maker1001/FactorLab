"""Matched-universe benchmark targets; lifecycle execution is shared elsewhere."""
import pandas as pd

from factorlab.research.cross_sectional_data import settled_funding
from factorlab.research.cross_sectional_portfolios import construct_targets


def benchmark_targets(panel, eligible, symbols, decision_index, *, gross=.8):
    close = panel.field('close').reindex(columns=symbols)
    allowed = eligible.reindex(index=decision_index, columns=symbols).fillna(False)
    returns = close.pct_change(fill_method=None)
    volatility = returns.rolling(168, min_periods=168).std().reindex(decision_index)
    equal = allowed.astype(float).div(allowed.sum(axis=1).replace(0, float('nan')), axis=0).fillna(0)*gross
    inverse = (1/volatility).where(allowed & volatility.gt(0))
    inverse = inverse.div(inverse.sum(axis=1), axis=0).fillna(0)*gross
    known, _ = settled_funding(panel, close.index)
    momentum = (close/close.shift(168)-1).reindex(decision_index).where(allowed)
    funding = -known.reindex(index=decision_index, columns=symbols).where(allowed)
    zero = equal*0
    output = dict(CASH=zero, DYNAMIC_EQUAL_WEIGHT=equal, DYNAMIC_INVERSE_VOLATILITY=inverse)
    for name, score in [('MOMENTUM_168_TOP5', momentum), ('FUNDING_LEVEL_BOTTOM5', funding)]:
        output[name] = construct_targets(score, volatility, zero, method='equal', k=5, gross=gross)
    # P11-03's relative-strength mechanism uses positive long-window momentum,
    # upper-half percentile-rank weights and a covariance-aware 15% vol ceiling.
    # Here only its admission universe and hard gross cap change to match P11-05.
    ranks = momentum.rank(axis=1, pct=True)
    strength = ranks.where(ranks.gt(.5) & momentum.gt(0), 0.)
    weights = strength.div(strength.sum(axis=1).replace(0, float('nan')), axis=0).fillna(0)
    variance = pd.Series(0., index=decision_index)
    for i, symbol in enumerate(symbols):
        for j in range(i, len(symbols)):
            other = symbols[j]
            covariance = returns[symbol].rolling(168).cov(returns[other]).reindex(decision_index)
            exposure = weights[symbol]*weights[other]
            variance += ((1 if i == j else 2)*exposure*covariance).where(exposure.ne(0), 0.)
    annual_volatility = (variance.clip(lower=0)*8760)**.5
    scale = (.15/annual_volatility).clip(upper=gross).fillna(0.)
    scale = scale.mask(annual_volatility.eq(0), gross)
    output['P11_03_RELATIVE_STRENGTH_24_168'] = weights.mul(scale, axis=0)
    return output
