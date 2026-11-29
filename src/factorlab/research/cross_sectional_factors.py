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


def factors(panel, eligible, specs):
    """Hourly features use full rolling observations, without price imputation.

    Market return is the contemporaneous equal-weight eligible universe, not a
    surviving fixed panel. Beta estimates use trailing common hourly returns.
    Risk variables remain predictors under test, never presumed alpha.
    """
    close = panel.field('close').reindex_like(eligible)
    volume = panel.field('volume').reindex_like(close)
    amount = panel.field('quote_volume').reindex_like(close)
    ret = close.pct_change(fill_method=None)
    market = ret.where(eligible).mean(axis=1)
    known, cumulative = settled_funding(panel, close.index)
    previous = close.shift(1)
    high, low = panel.field('high').reindex_like(close), panel.field('low').reindex_like(close)
    tr = pd.DataFrame(np.maximum.reduce([(high-low).to_numpy(),
        (high-previous).abs().to_numpy(), (low-previous).abs().to_numpy()]),
        index=close.index, columns=close.columns)
    output = {}
    for spec in specs:
        kind, h = spec['kind'], spec['hours']
        if spec not in definitions():
            raise ValueError('unknown factor definition')
        momentum = close.pct_change(h, fill_method=None) if h else None
        if kind == 'momentum':
            value = momentum
        elif kind == 'risk_momentum':
            value = momentum / ret.rolling(h).std().replace(0, np.nan)
        elif kind == 'skip_momentum':
            value = close.shift(24) / close.shift(h) - 1
        elif kind == 'reversal':
            value = -momentum
        elif kind == 'deviation':
            value = (close.rolling(h).mean() - close) / close.rolling(h).std().replace(0, np.nan)
        elif kind in ('residual_reversal', 'beta', 'idiosyncratic_volatility'):
            window = max(720, h)
            beta = ret.rolling(window).cov(market).div(market.rolling(window).var().replace(0, np.nan), axis=0)
            if kind == 'beta':
                value = beta
            else:
                # Each historical residual uses the beta already estimated then.
                residual = ret - beta.shift(1).mul(market, axis=0)
                value = -residual.rolling(h).sum() if kind == 'residual_reversal' else residual.rolling(h).std()
        elif kind == 'extreme_reversal':
            z = momentum / (ret.rolling(720).std() * np.sqrt(h)).replace(0, np.nan)
            value = -z.where(z.abs() >= 2, 0).where(z.notna())
        elif kind == 'volatility':
            value = ret.rolling(h).std()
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
            value = cumulative - cumulative.shift(h)
        elif kind == 'funding_change':
            value = known - known.shift(h)
        elif kind == 'funding_extreme':
            rank = known.where(eligible).rank(axis=1, pct=True)
            value = (rank - .5).where((rank <= .1) | (rank >= .9), 0).where(rank.notna())
        elif kind == 'funding_momentum':
            value = known * momentum
        output[spec['id']] = value.replace([np.inf, -np.inf], np.nan).where(eligible)
    return output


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
