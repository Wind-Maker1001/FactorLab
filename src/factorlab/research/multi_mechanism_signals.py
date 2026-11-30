"""Hourly causal targets, decided after close for execution on the next bar.

Funding observations must be rates already published at the indexed close,
not future realised settlements. Missing observations carry past publications.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from factorlab.portfolio.weights import equal_weights
from factorlab.research.feature_cache import FeatureSession

HOURS_PER_YEAR = 365 * 24


def candidates() -> list[dict]:
    """24 stable active definitions, each with a 15% annual risk ceiling.

    Each mechanism has short/long hourly horizons (24,168) and (72,504):
    one day/one week and three days/three weeks. No fitted parameters.
    """
    groups = {
        'trend': ('dual_ma', 'time_momentum', 'breakout'),
        'mean_reversion': ('vol_deviation', 'range_reversion', 'regime_contrarian'),
        'cross_section': ('relative_strength', 'cross_momentum', 'rank_risk'),
        'risk_overlay': ('vol_target', 'regime_risk', 'funding_filter'),
    }
    return [dict(id=f'{mechanism}_{short}_{long}', family=family,
                 mechanism=mechanism, short_hours=short, long_hours=long,
                 vol_target=0.15)
            for family, mechanisms in groups.items() for mechanism in mechanisms
            for short, long in ((24, 168), (72, 504))]


def controls() -> list[dict]:
    """CASH and initial equal-capital BH, without active risk overlays.

    BH holdings drift with prices; they are not rebalanced every bar.
    """
    return [dict(id='CASH', mechanism='cash'), dict(id='BH', mechanism='buy_hold')]


def _budget(scores: pd.DataFrame) -> pd.DataFrame:
    positive = scores.clip(lower=0).fillna(0.0)
    return positive.div(positive.sum(axis=1).replace(0, np.nan), axis=0).fillna(0.0)


def target_weights(close: pd.DataFrame, candidate: dict,
                   funding: pd.DataFrame | None = None, *, cache=None,
                   _features=None) -> pd.DataFrame:
    """Same-shape long-only targets with one shared gross budget <= 1.

    Inputs require consecutive hourly timestamps and positive finite prices.
    Active books warm up for a full long-window return history. Risk uses
    trailing return covariance projected onto today's proposed allocation,
    including correlations, without leverage. Flat observed returns allow full
    gross; 15% is an ex-ante ceiling, not a realised-volatility guarantee.
    Funding-filter candidates hold cash until a rate has been published.
    """
    if (not isinstance(close.index, pd.DatetimeIndex) or not close.index.is_unique
            or not close.index.is_monotonic_increasing or not close.columns.is_unique
            or close.empty or not np.isfinite(close.to_numpy()).all()
            or (close <= 0).any().any()):
        raise ValueError('close requires unique ordered timestamps/assets and positive finite prices')
    if len(close) > 1 and not (close.index.to_series().diff().iloc[1:] == pd.Timedelta(hours=1)).all():
        raise ValueError('close must contain consecutive hourly bars')
    mechanism = candidate['mechanism']
    if mechanism == 'cash':
        return close * 0.0
    if mechanism == 'buy_hold':
        return _budget(close.div(close.iloc[0]).mul(equal_weights(close.columns).to_numpy()))
    if candidate not in candidates():
        raise ValueError('unknown active candidate definition')
    short, long = candidate['short_hours'], candidate['long_hours']
    session = _features if _features is not None else (
        cache.session({'close': close}) if cache else FeatureSession({'close': close}))

    def feature(kind, hours):
        def compute(data):
            prices = data['close']
            if kind == 'momentum':
                return prices.pct_change(hours, fill_method=None)
            if kind == 'volatility':
                return prices.pct_change(fill_method=None).rolling(hours).std()
            if kind == 'breakout':
                return prices.shift(1).rolling(hours).max()
            return getattr(prices.rolling(hours), kind)()
        return session.get('market_v1:' + kind, dict(hours=hours), compute,
                           lookback=hours + 1)

    mean = feature('mean', long)
    fast = feature('mean', short)
    momentum = feature('momentum', long)
    recent = feature('momentum', short)
    volatility = feature('volatility', long)
    if mechanism == 'dual_ma':
        scores = (fast > mean).astype(float)
    elif mechanism == 'time_momentum':
        scores = (momentum > 0).astype(float)
    elif mechanism == 'breakout':
        scores = (close > feature('breakout', long)).astype(float)
    elif mechanism == 'vol_deviation':
        scores = ((mean - close) / close / volatility).clip(0, 3)
    elif mechanism == 'range_reversion':
        low, high = feature('min', long), feature('max', long)
        location = (close - low) / (high - low).replace(0, np.nan)
        scores = (0.5 - location).clip(lower=0)
    elif mechanism == 'regime_contrarian':
        scores = (-recent).clip(lower=0).where(momentum > 0, 0.0)
    elif mechanism in ('relative_strength', 'cross_momentum', 'rank_risk'):
        metric = momentum if mechanism == 'relative_strength' else momentum - recent
        if mechanism == 'rank_risk':
            metric = momentum / volatility.replace(0, np.nan)
        ranks = metric.rank(axis=1, pct=True, method='average')
        scores = ranks.where((ranks > 0.5) & (momentum > 0), 0.0)
    else:
        scores = pd.DataFrame(1.0, index=close.index, columns=close.columns)
        if mechanism == 'regime_risk':
            scores = scores.where((close > mean) & (recent > 0), 0.0)
        elif mechanism == 'funding_filter':
            if funding is None:
                raise ValueError('funding_filter requires published funding observations')
            if not funding.index.equals(close.index) or not funding.columns.equals(close.columns):
                raise ValueError('funding must have the same index and columns as close')
            if np.isinf(funding.to_numpy()).any():
                raise ValueError('published funding must be finite or missing')
            scores = scores.where(funding.ffill() <= 0, 0.0)
    weights = _budget(scores)
    variance = pd.Series(0.0, index=close.index)
    for i, asset in enumerate(close.columns):
        for j in range(i, len(close.columns)):
            other = close.columns[j]
            def covariance_kernel(data, asset=asset, other=other):
                returns = data['close'].pct_change(fill_method=None)
                return returns[asset].rolling(long).cov(returns[other]).to_frame('covariance')
            covariance = session.get(
                'market_v1:covariance', dict(hours=long, asset=asset, other=other),
                covariance_kernel, lookback=long + 1).iloc[:, 0]
            variance += (1 if i == j else 2) * weights[asset] * weights[other] * covariance
    annual_vol = np.sqrt(variance.clip(lower=0) * HOURS_PER_YEAR)
    scale = (candidate['vol_target'] / annual_vol).clip(upper=1).fillna(0.0)
    scale = scale.mask(annual_vol == 0, 1.0)
    return weights.mul(scale, axis=0)


def target_weights_batch(close, definitions, funding=None, *, cache=None):
    """Share market primitives, never candidate allocations or risk decisions."""
    session = cache.session({'close': close}) if cache else FeatureSession({'close': close})
    return {candidate['id']: target_weights(close, candidate, funding, _features=session)
            for candidate in definitions}


__all__ = ['candidates', 'controls', 'target_weights', 'target_weights_batch']
