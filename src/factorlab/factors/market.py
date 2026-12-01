"""Frozen hourly market formulas, independent of research orchestration."""
import numpy as np
import pandas as pd

from factorlab.compute.operators import returns, rolling_std, beta as market_beta, residual_returns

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
    ret = shared('returns', lambda: returns(close))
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
        momentum = shared(('momentum', h), lambda: returns(close, h)) if h else None
        volatility = lambda window: shared(('volatility', window), lambda: rolling_std(ret, window))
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
            beta = shared(('beta', window), lambda: market_beta(ret, market, window))
            if kind == 'beta':
                value = beta
            else:
                # Each historical residual uses the beta already estimated then.
                residual = shared(('residual', window), lambda: residual_returns(ret, market, beta, lag=1))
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


