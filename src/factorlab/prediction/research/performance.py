"""Portfolio-currency performance on equally spaced, explicitly valued NAV."""
from decimal import Decimal

from factorlab.metrics.risk import maximum_drawdown, sharpe_ratio, sortino_ratio

D = Decimal


def aggregate_views(views):
    if not views or len({row['time'] for row in views}) != 1:
        raise ValueError('platform views must share one valuation instant')
    return dict(time=views[0]['time'], nav_usd=sum((row['nav_usd'] for row in views), D(0)),
                available_usd=sum((row['available_cash'] * row['fx'] for row in views), D(0)),
                unsettled_usd=sum((row['unsettled_assets'] * row['fx'] for row in views), D(0)))


def performance(curve, *, initial_nav, periods_per_year):
    if initial_nav <= 0 or periods_per_year <= 0:
        raise ValueError('positive initial NAV and annualization required')
    if len(curve) < 2:
        return dict(maximum_drawdown=None, sharpe=None, sortino=None,
                    reason='fewer than two regular NAV observations')
    intervals = [b['time'] - a['time'] for a, b in zip(curve, curve[1:])]
    if min(intervals).total_seconds() <= 0 or len(set(intervals)) != 1:
        raise ValueError('risk statistics require equally spaced chronological NAV')
    nav = [row['nav_usd'] for row in curve]
    if any(value < 0 for value in nav):
        raise ValueError('fully collateralized NAV cannot be negative')
    if any(value == 0 for value in nav):
        return dict(maximum_drawdown=-1.0, sharpe=None, sortino=None,
                    reason='portfolio exhausted; return ratios undefined after zero NAV')
    normalized = [float(value / initial_nav) for value in nav]
    returns = [float(b / a - 1) for a, b in zip(nav, nav[1:])]
    def finite(value):
        import math
        return value if math.isfinite(value) else None
    return dict(maximum_drawdown=finite(maximum_drawdown(normalized)),
                sharpe=finite(sharpe_ratio(returns, periods_per_year=periods_per_year)),
                sortino=finite(sortino_ratio(returns, periods_per_year=periods_per_year)),
                observations=len(nav), return_observations=len(returns),
                periods_per_year=periods_per_year,
                reason='undefined zero-variance ratios are null')
