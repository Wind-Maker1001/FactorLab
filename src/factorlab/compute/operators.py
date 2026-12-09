"""Calendar-preserving Pandas financial operators (sample variance, ddof=1)."""


def returns(prices, periods=1):
    """Simple price returns without filling missing calendar observations."""
    return prices.pct_change(periods, fill_method=None)


def volatility(prices, window):
    """Full-window sample standard deviation of one-observation returns."""
    return rolling_std(returns(prices), window)


def rolling_std(values, window):
    """Full-window sample standard deviation without calendar compression."""
    return values.rolling(window).std()


def market_feature(prices, kind, window):
    """Trusted market primitives; breakout excludes the decision observation."""
    if kind == 'momentum':
        return returns(prices, window)
    if kind == 'volatility':
        return volatility(prices, window)
    if kind == 'breakout':
        return prices.shift(1).rolling(window).max()
    if kind not in ('mean', 'min', 'max'):
        raise ValueError('unknown market primitive')
    return getattr(prices.rolling(window), kind)()


def rolling_covariance(values, market, window):
    """Full-window sample covariance with Pandas label alignment and no filling."""
    import pandas as pd
    from .rolling import covariance
    values, market = values.align(market, join='outer', axis=0)
    if isinstance(values, pd.Series):
        result = covariance(values.to_numpy()[:, None], market.to_numpy(), window)
        return pd.Series(result[:, 0], index=values.index, name=values.name)
    result = covariance(values.to_numpy(), market.to_numpy(), window)
    return pd.DataFrame(result, index=values.index, columns=values.columns)


def rolling_covariance_matrix(values, window):
    """Full-window pairwise covariance matrix in Pandas rolling-matrix order."""
    import numpy as np
    import pandas as pd
    blocks = [rolling_covariance(values, values.iloc[:, column], window).to_numpy()
              for column in range(len(values.columns))]
    result = np.stack(blocks, axis=1).reshape(-1, len(values.columns))
    index = pd.MultiIndex.from_product([values.index, values.columns])
    return pd.DataFrame(result, index=index, columns=values.columns)


def beta(returns, market, window):
    """Sample covariance/variance beta, without clipping or contemporaneous lag."""
    import numpy as np
    return rolling_covariance(returns, market, window).div(
        rolling_covariance(market, market, window).replace(0, np.nan), axis=0)


def residual_returns(returns, market, coefficients, *, lag):
    """Residuals with an explicit coefficient-availability lag."""
    return returns - coefficients.shift(lag).mul(market, axis=0)


def covariance(prices, asset, other, window):
    """Pairwise full-window sample covariance in the original Pandas order."""
    value = returns(prices)
    return rolling_covariance(value[asset], value[other], window).to_frame('covariance')
