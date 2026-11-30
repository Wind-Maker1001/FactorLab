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


def beta(returns, market, window):
    """Sample covariance/variance beta, without clipping or contemporaneous lag."""
    import numpy as np
    return returns.rolling(window).cov(market).div(
        market.rolling(window).var().replace(0, np.nan), axis=0)


def residual_returns(returns, market, coefficients, *, lag):
    """Residuals with an explicit coefficient-availability lag."""
    return returns - coefficients.shift(lag).mul(market, axis=0)


def covariance(prices, asset, other, window):
    """Pairwise full-window sample covariance in the original Pandas order."""
    value = returns(prices)
    return value[asset].rolling(window).cov(value[other]).to_frame('covariance')
