"""Causal cross-sectional factor definitions and observed-calendar labels."""
import numpy as np
import pandas as pd

from factorlab.factors.preprocess import preprocess_wide
from factorlab.research.cross_sectional_data import settled_funding


def definitions():
    """Finite research family; identifiers determine no fitted direction."""
    result = [dict(id=f'momentum_{h}', kind='momentum', hours=h)
              for h in (24, 72, 168, 336, 720)]
    result += [dict(id=f'{kind}_{h}', kind=kind, hours=h)
               for kind, periods in {
                   'risk_momentum': (168, 720), 'skip_momentum': (168, 720),
                   'reversal': (24, 72), 'deviation': (24, 168),
                   'residual_reversal': (24, 72), 'extreme_reversal': (24, 72),
                   'volatility': (168, 720), 'downside_volatility': (168, 720),
                   'atr': (168,), 'beta': (720,), 'idiosyncratic_volatility': (720,),
                   'drawdown': (168, 720), 'relative_volume': (24, 168),
                   'volume_change': (24, 168), 'amount_change': (24, 168),
                   'signed_volume': (24, 168), 'illiquidity': (168,),
                   'funding_sum': (24, 168), 'funding_change': (24, 168),
                   'funding_momentum': (168,),
               }.items() for h in periods]
    result += [dict(id='funding_level', kind='funding_level', hours=0),
               dict(id='funding_extreme', kind='funding_extreme', hours=0)]
    return result


def funding_sum(cumulative, hours):
    """Observed cumulative settlements differenced on the hourly bar calendar."""
    return cumulative - cumulative.shift(hours)


def factors(panel, eligible, specs, *, cache=None):
    """Hourly features use full rolling observations, without price imputation.

    Market return is the contemporaneous equal-weight eligible universe, not a
    surviving fixed panel. Beta estimates use trailing common hourly returns.
    Risk variables remain predictors under test, never presumed alpha.
    """
    close = panel.field('close').reindex_like(eligible)
    known, cumulative = settled_funding(panel, close.index)
    inputs = {field: panel.field(field).reindex_like(close)
              for field in ('close', 'volume', 'quote_volume', 'high', 'low')}
    inputs.update(eligible=eligible, known=known.reindex_like(close),
                  cumulative=cumulative.reindex_like(close))
    if cache is None:
        return _calculate_factors(inputs, specs, {})
    session = cache.session(inputs)
    workspaces = {}

    def calculate(data, spec):
        start = data['close'].index[0]
        memo = workspaces.setdefault(start, {})
        return _calculate_factors(data, [spec], memo)[spec['id']]

    output = {}
    for spec in specs:
        if spec not in definitions():
            raise ValueError('unknown factor definition')
        output[spec['id']] = session.get(
            'cross_sectional_v1:' + spec['id'], spec,
            lambda data, spec=spec: calculate(data, spec), lookback=_lookback(spec))
    return output


def _lookback(spec):
    kind, h = spec['kind'], spec['hours']
    # Price-level rolling variance retains floating-point history beyond its
    # mathematical window; preserve the original kernel's numerical state.
    if kind == 'deviation':
        return None
    if kind in ('residual_reversal', 'idiosyncratic_volatility'):
        return max(720, h) + h + 2
    if kind in ('beta', 'extreme_reversal'):
        return max(720, h) + 1
    if kind in ('relative_volume', 'volume_change', 'amount_change'):
        return max(24, 2*h)
    return max(24 if kind == 'skip_momentum' else 0, h) + 1


def _calculate_factors(inputs, specs, memo):
    def shared(key, compute):
        if key not in memo:
            memo[key] = compute()
        return memo[key]

    close, eligible = inputs['close'], inputs['eligible']
    volume, amount = inputs['volume'], inputs['quote_volume']
    ret = shared('returns', lambda: close.pct_change(fill_method=None))
    market = shared('market', lambda: ret.where(eligible).mean(axis=1))
    known, cumulative = inputs['known'], inputs['cumulative']
    previous = close.shift(1)
    high, low = inputs['high'], inputs['low']
    tr = shared('true_range', lambda: pd.DataFrame(np.maximum.reduce([
        (high-low).to_numpy(), (high-previous).abs().to_numpy(),
        (low-previous).abs().to_numpy()]), index=close.index, columns=close.columns))
    output = {}
    for spec in specs:
        kind, h = spec['kind'], spec['hours']
        if spec not in definitions():
            raise ValueError('unknown factor definition')
        momentum = shared(('momentum', h), lambda: close.pct_change(h, fill_method=None)) if h else None
        volatility = lambda window: shared(('volatility', window), lambda: ret.rolling(window).std())
        if kind == 'momentum':
            value = momentum
        elif kind == 'risk_momentum':
            value = momentum / volatility(h).replace(0, np.nan)
        elif kind == 'skip_momentum':
            value = close.shift(24) / close.shift(h) - 1
        elif kind == 'reversal':
            value = -momentum
        elif kind == 'deviation':
            value = (close.rolling(h).mean() - close) / close.rolling(h).std().replace(0, np.nan)
        elif kind in ('residual_reversal', 'beta', 'idiosyncratic_volatility'):
            window = max(720, h)
            beta = shared(('beta', window), lambda: ret.rolling(window).cov(market).div(
                market.rolling(window).var().replace(0, np.nan), axis=0))
            if kind == 'beta':
                value = beta
            else:
                # Each historical residual uses the beta already estimated then.
                residual = shared(('residual', window), lambda: ret - beta.shift(1).mul(market, axis=0))
                value = -residual.rolling(h).sum() if kind == 'residual_reversal' else residual.rolling(h).std()
        elif kind == 'extreme_reversal':
            z = momentum / (volatility(720) * np.sqrt(h)).replace(0, np.nan)
            value = -z.where(z.abs() >= 2, 0).where(z.notna())
        elif kind == 'volatility':
            value = volatility(h)
        elif kind == 'downside_volatility':
            value = np.sqrt(ret.clip(upper=0).pow(2).rolling(h).mean())
        elif kind == 'atr':
            value = tr.rolling(h).mean() / close
        elif kind == 'drawdown':
            value = close / close.rolling(h).max() - 1
        elif kind == 'relative_volume':
            value = volume.rolling(24).mean() / volume.rolling(h*2).mean().replace(0, np.nan)
        elif kind in ('volume_change', 'amount_change'):
            source = volume if kind == 'volume_change' else amount
            total = source.rolling(h).sum()
            value = total / total.shift(h).replace(0, np.nan) - 1
        elif kind == 'signed_volume':
            value = (np.sign(ret) * amount).rolling(h).sum() / amount.rolling(h).sum().replace(0, np.nan)
        elif kind == 'illiquidity':
            value = (ret.abs() / amount.replace(0, np.nan)).rolling(h).mean()
        elif kind == 'funding_level':
            value = known
        elif kind == 'funding_sum':
            value = funding_sum(cumulative, h)
        elif kind == 'funding_change':
            value = known - known.shift(h)
        elif kind == 'funding_extreme':
            rank = known.where(eligible).rank(axis=1, pct=True)
            value = (rank - .5).where((rank <= .1) | (rank >= .9), 0).where(rank.notna())
        elif kind == 'funding_momentum':
            value = known * momentum
        output[spec['id']] = value.replace([np.inf, -np.inf], np.nan).where(eligible)
    return output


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
