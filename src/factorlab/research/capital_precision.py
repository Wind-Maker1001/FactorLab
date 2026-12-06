"""Precision comparison and derived economic path metrics for capital replay."""
from decimal import Decimal as D
import json
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from factorlab.trading.contracts import Side
from factorlab.trading.portfolio_execution import PortfolioExecutor
from .capital_execution import ContinuousPortfolio


class IntegerShortExecutor(PortfolioExecutor):
    """Keep opening-short allocation integer after public risk-budget clipping."""

    def _allocate_opening(self, plan, account, equity, order, step):
        intent = order['record'].snapshot.intent
        if intent.side == Side.SELL:
            step = D(1)
        return super()._allocate_opening(plan, account, equity, order, step)


class PrecisionPortfolio(ContinuousPortfolio):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.executor = IntegerShortExecutor(self.adapter, self.store, clock=lambda: self.now)
        self.margin_marks = []

    def set_market(self, now, prices, session):
        super().set_market(now, prices, session)
        if now.astimezone(ZoneInfo('America/New_York')).hour == 16:
            snapshot = self.snapshot()
            usage = snapshot['risk'].equity_margin_usage or {}
            maintenance = sum((row.get('maintenance', D(0)) for row in usage.values()), D(0))
            self.margin_marks.append(dict(date=session, maintenance_margin_usd=float(maintenance),
                maintenance_margin_nav=float(maintenance / snapshot['nav'])))


def derived_metrics(daily, decisions, capital, sleeves, execution):
    """Use 252 sessions/year and zero cash hurdle; turnover is traded gross/prior NAV."""
    nav = daily.nav.astype(float)
    previous_nav = nav.shift(1, fill_value=float(capital))
    returns = nav / previous_nav - 1
    volatility = float(returns.std(ddof=1)) if len(returns) > 1 else 0.
    downside = float(np.sqrt(np.mean(np.minimum(returns.to_numpy(), 0.) ** 2)))
    annual_return = float((nav.iloc[-1] / capital) ** (252 / len(nav)) - 1)
    drawdown = float((nav / nav.cummax().clip(lower=capital) - 1).min())
    traded = decisions.groupby('date').filled_notional.sum()
    traded.index = pd.to_datetime(traded.index)
    turnover = traded.reindex(daily.index, fill_value=0).astype(float) / previous_nav
    concentration = []
    for row in sleeves.itertuples():
        positions = json.loads(row.actual_positions)
        prices = execution.prices(pd.Timestamp(row.date), list(positions), 'close')
        values = [abs(float(D(str(quantity)) * prices[symbol]))
                  for symbol, quantity in positions.items() if D(str(quantity))]
        gross = sum(values)
        concentration.append(dict(date=row.date,
            max_absolute_position_nav=max(values, default=0.) / float(row.nav),
            gross_weight_hhi=sum((value / gross) ** 2 for value in values) if gross else 0.,
            active_positions=len(values)))
    concentration = pd.DataFrame(concentration).set_index('date')
    result = dict(annualized_return=annual_return, annualized_volatility=volatility * np.sqrt(252),
        sharpe_zero_hurdle=float(returns.mean() / volatility * np.sqrt(252)) if volatility else None,
        sortino_zero_hurdle=float(returns.mean() / downside * np.sqrt(252)) if downside else None,
        calmar=annual_return / abs(drawdown) if drawdown else None,
        total_gross_turnover=float(turnover.sum()), annualized_gross_turnover=float(turnover.mean() * 252),
        peak_daily_gross_turnover=float(turnover.max()),
        turnover_convention='sum absolute executed fill notionals / prior-session NAV; not divided by two')
    series = dict(gross_leverage=daily.gross, net_exposure=daily.net,
        effective_gross_leverage=daily.effective_gross, effective_net_exposure=daily.effective_net,
        long_exposure=(daily.gross + daily.net) / 2,
        short_exposure=(daily.gross - daily.net) / 2,
        initial_margin_nav=daily.utilization,
        initial_margin_usd=daily.utilization * nav,
        cash_nav=daily.cash / nav,
        max_absolute_position_nav=concentration.max_absolute_position_nav,
        concentration_gross_weight_hhi=concentration.gross_weight_hhi,
        active_positions=concentration.active_positions)
    for name, values in series.items():
        result['mean_' + name] = float(values.mean())
        result['minimum_' + name] = float(values.min())
        result['maximum_' + name] = float(values.max())
    return result
