"""Supplemental descriptive metrics from original replay outputs and actual fills."""
from __future__ import annotations

from collections import deque
import math

import numpy as np
import pandas as pd

from factorlab.metrics.risk import compound_nav, downside_rms


def return_metrics(returns):
    """Daily simple net returns, zero cash hurdle, 365-day annualization."""
    r = np.asarray(returns, dtype=float)
    nav = compound_nav(r)
    drawdown = 1 - nav / np.maximum.accumulate(nav)
    annual_mean = float(r.mean() * 365)
    vol = float(r.std(ddof=1) * math.sqrt(365)) if len(r) > 1 else 0.
    downside = float(downside_rms(r) * math.sqrt(365))
    cagr = float(nav[-1] ** (365 / len(r)) - 1)
    maximum = float(drawdown.max())
    metrics = dict(days=len(r), net_return=float(nav[-1] - 1), annual_mean_net_return=annual_mean,
        cagr=cagr, annual_volatility=vol, sharpe=annual_mean / vol if vol else None,
        sortino=annual_mean / downside if downside else None,
        max_drawdown=maximum, calmar=cagr / maximum if maximum else None)
    for level in (.95, .99):
        # Fractional order-statistic integration preserves exactly 1-level tail mass.
        losses = np.sort(-r)[::-1]
        mass = len(r) * (1 - level)
        whole = int(math.floor(mass))
        tail = (losses[:whole].sum() + (mass - whole) * losses[whole]) / mass
        metrics[f'var{int(level*100)}'] = float(np.quantile(-r, level))
        metrics[f'cvar{int(level*100)}'] = float(tail)
        metrics[f'tail_observations{int(level*100)}'] = float(mass)
    return metrics


def execution_metrics(result, bars, capital, targets=None, *, include_returns=True):
    """Return metrics plus fill notional turnover, FIFO duration and adverse slippage.

    Holding duration is quantity-weighted FIFO closed-lot hours; remaining quantity
    is reported separately. Utilization is actual daily marked gross divided by
    the last executable target gross, not a counterfactual capacity estimate.
    """
    daily, fills = result['daily'], result['fills']
    metrics = return_metrics(daily['return']) if include_returns else {}
    turnover = slippage = closed_quantity = weighted_hours = 0.
    lots = {symbol: deque() for symbol in bars}
    for fill in fills.to_dict('records'):
        symbol, quantity = fill['symbol'], float(fill['quantity'])
        timestamp = pd.Timestamp(fill['timestamp'])
        frame = bars[symbol]
        reference = (float(fill['reference_price']) if 'reference_price' in fill else
            float(frame.loc[timestamp, 'close' if fill['reason'] == 'final_liquidation' else 'open']))
        sign = 1 if fill['side'].upper() == 'BUY' else -1
        turnover += quantity * float(fill['price'])
        slippage += sign * quantity * (float(fill['price']) - reference)
        if sign == 1:
            lots[symbol].append([timestamp, quantity])
        else:
            remaining = quantity
            while remaining > 1e-12 and lots[symbol]:
                bought, held = lots[symbol][0]
                sold = min(remaining, held)
                weighted_hours += sold * (timestamp - bought).total_seconds() / 3600
                closed_quantity += sold
                remaining -= sold
                if sold == held:
                    lots[symbol].popleft()
                else:
                    lots[symbol][0][1] -= sold
    metrics.update(fees=float(result['metrics']['fees']), funding=float(result['metrics']['funding']),
        slippage_usdt=slippage, slippage_fraction_capital=slippage / capital,
        turnover_notional_usdt=turnover, turnover_gross_capital=turnover / capital,
        annual_turnover=turnover / capital * 365 / len(daily), trade_count=len(fills),
        holding_duration_hours=weighted_hours / closed_quantity if closed_quantity else None,
        holding_duration_weighting='closed_quantity_FIFO',
        residual_quantity={s: sum(q for _, q in book) for s, book in lots.items()},
        mean_exposure=float(daily.gross.mean()), max_exposure=float(daily.gross.max()),
        exposure_observation='daily_close_after_liquidation',
        exit_failure_ratio=float(bool(result['residuals'])),
        capacity_usdt=result.get('capacity_usdt'), max_participation=result.get('max_participation'))
    hourly = result.get('hourly')
    if hourly is not None:
        all_exposure = hourly['gross'].astype(float) / hourly['equity'].astype(float)
        opens = hourly.loc[hourly.phase.eq('open')]
        exposure = opens['gross'].astype(float) / opens['equity'].astype(float)
        metrics.update(mean_exposure=float(exposure.mean()), max_exposure=float(all_exposure.max()),
            exposure_observation='equal_duration_hourly_post_policy_opens_peak_all_events', exposure_hours=len(opens),
            invested_hour_fraction=float((exposure > 0).mean()),
            mean_capital_utilization=float(((opens.entry_collateral + opens.pending) / capital).mean()),
            peak_capital_utilization=float(((hourly.entry_collateral + hourly.pending) / capital).max()),
            annual_funding_fraction_capital=float(result['metrics']['funding']) / capital * 365 / len(daily))
    if targets is not None:
        gross = targets.sum(axis=1)
        # A signal at t executes strictly after t; replay delays belong in caller's target index.
        executable = gross.copy()
        executable.index = executable.index + pd.Timedelta(hours=1)
        observed = exposure if hourly is not None else daily.gross
        intended = executable.reindex(executable.index.union(observed.index)).ffill().reindex(observed.index)
        active = intended > 0
        metrics.update(mean_target_gross=float(gross.mean()),
            exposure_utilization=float((observed[active] / intended[active]).mean()) if active.any() else None)
    return metrics


def benchmark_calendar(rows, *, complete_days):
    """Keep obligation valuations on the complete calendar without imputing returns."""
    rows = rows.copy()
    rows['date'] = pd.to_datetime(rows.date, utc=True).dt.normalize().dt.tz_localize(None)
    rows = rows.sort_values('date').reset_index(drop=True)
    if len(rows) != complete_days or rows.date.duplicated().any():
        raise ValueError('Incomplete supplemental calendar')
    return rows


def benchmark_valuation(rows, *, capital):
    """Describe account marks separately from executable investment performance."""
    rows = rows.sort_values('date')
    return dict(terminal_equity_usdt=float(rows.equity.iloc[-1]),
        terminal_pnl_usdt=float(rows.equity.iloc[-1]-capital),
        minimum_equity_usdt=float(rows.equity.min()),
        valuation_only_days=int(rows.valuation_only.sum()),
        interpretation='Unresolved obligation valuation, not investment performance'
            if rows.valuation_only.any() else 'Executable account marks')
