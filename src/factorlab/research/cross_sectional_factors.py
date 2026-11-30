"""Causal cross-sectional factor definitions and observed-calendar labels."""
import pandas as pd

from factorlab.factors.market import definitions
from factorlab.factors.preprocess import preprocess_wide
from factorlab.research.cross_sectional_data import settled_funding


def factors(panel, eligible, specs, *, cache=None):
    """Hourly features use full rolling observations, without price imputation.

    Market return is the contemporaneous equal-weight eligible universe, not a
    surviving fixed panel. Beta estimates use trailing common hourly returns.
    Risk variables remain predictors under test, never presumed alpha.
    """
    close = panel.field('close').reindex_like(eligible)
    known, cumulative = settled_funding(panel, close.index)
    inputs = {'close': close, **{field: panel.field(field).reindex_like(close)
              for field in ('volume', 'quote_volume', 'high', 'low')}}
    inputs.update(eligible=eligible, known=known.reindex_like(close),
                  cumulative=cumulative.reindex_like(close))
    from factorlab.factors.registry_v2 import FactorDefinition, FactorRegistryV2
    registry = FactorRegistryV2()
    registered = {}
    for spec in specs:
        if spec not in definitions():
            raise ValueError('unknown factor definition')
        registered[spec['id']] = FactorDefinition.market(spec['id'])
    if not registered:
        return {}
    registry.register_many(registered.values())
    return registry.freeze().compute_market(
        inputs, [definition.ref for definition in registered.values()], cache=cache)


def market_breadth(panel, eligible, *, cache=None):
    """Fraction of observed, eligible assets with a positive last-hour return.

    This reusable market state is not added to the historical frozen factor
    family; callers include it only in separately identified new experiments.
    """
    close = panel.field('close').reindex_like(eligible)

    def compute(data):
        returns = data['close'].pct_change(fill_method=None)
        observed = returns.notna() & data['eligible']
        return returns.gt(0).where(observed).mean(axis=1).to_frame('market_breadth')

    if cache is None:
        return compute(dict(close=close, eligible=eligible))
    return cache.session(dict(close=close, eligible=eligible)).get(
        'market_breadth_v1', {}, compute, lookback=1)


def transform(values, eligible, method, winsor_quantile):
    """Per-decision cross-sectional transforms; no fitted full-history moments."""
    return preprocess_wide(values.where(eligible), method=method,
                           lower_quantile=winsor_quantile, upper_quantile=1-winsor_quantile)


def forward_labels(panel, days):
    """Next-open to horizon-open raw returns, indexed by the signal bar open.

    Labels are unavailable if any intervening hourly bar is absent. Admission
    uses signal-time eligibility only, never endpoint survival. Maturity is the
    horizon-open timestamp, and must precede a training/selection boundary.
    """
    opened = panel.field('open')
    hours = days * 24
    value = opened.shift(-(hours+1)) / opened.shift(-1) - 1
    count = opened.notna().rolling(hours+1).sum().shift(-(hours+1))
    return value.where(count.eq(hours+1))


def mature_slice(values, start, end, horizon_days):
    """Half-open signal window with labels strictly mature before its end."""
    maturity = values.index + pd.Timedelta(hours=1, days=horizon_days)
    return values.loc[(values.index >= pd.Timestamp(start)) & (maturity < pd.Timestamp(end))]
