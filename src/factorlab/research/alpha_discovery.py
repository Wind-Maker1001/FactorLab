"""Fixed conditional hypotheses for the P14-04 historical-reuse experiment."""
import numpy as np
import pandas as pd

from factorlab.compute.operators import beta as market_beta, residual_returns, returns as price_returns
from factorlab.factors.market import funding_sum
from factorlab.research.cross_sectional_data import settled_funding, PreparedMarketPanel
from factorlab.research.cross_sectional_factors import definitions, factors
from factorlab.portfolio.construction import construct_targets


def mechanism_scores(panel, eligible):
    """Use completed bars and funding published strictly before the next open.

    Residuals subtract the equal-weight eligible market using the beta estimated
    one hour earlier. Funding ranks and breadth are cross-sectional observations
    at the decision, not regimes fitted to subsequent returns.
    """
    panel = PreparedMarketPanel(panel, ('close', 'quote_volume', 'volume', 'high', 'low'))
    close = panel.field('close').reindex_like(eligible)
    returns = price_returns(close)
    market = returns.where(eligible).mean(axis=1)
    beta = market_beta(returns, market, 720)
    residual = residual_returns(returns, market, beta, lag=1)
    residual_vol = residual.rolling(720).std().replace(0, np.nan)
    residual_week = residual.rolling(168).sum()
    continuation = residual.shift(24).rolling(144).sum() / (residual_vol * np.sqrt(144))
    _, funding = settled_funding(panel, close.index)
    funding_week = funding - funding.shift(168)
    funding_rank = funding_week.where(eligible).rank(axis=1, pct=True) - .5
    residual_rank = residual_week.where(eligible).rank(axis=1, pct=True) - .5
    disagreement = (funding_rank * residual_rank).lt(0)
    crowding = (-funding_rank * residual_rank.abs()).where(disagreement, 0.)
    crowding = crowding.where(funding_week.notna() & residual_week.notna())
    amount = panel.field('quote_volume').reindex_like(close)
    volume_ratio = amount.rolling(24).mean() / amount.shift(24).rolling(168).mean().replace(0, np.nan)
    breadth = close.pct_change(168, fill_method=None).where(eligible)
    breadth = breadth.gt(0).where(breadth.notna()).mean(axis=1)
    reversal = -residual.rolling(24).sum() / (residual_vol * np.sqrt(24))
    reversal *= np.log(volume_ratio).clip(lower=0)
    reversal = reversal.mul(breadth.between(.3, .7).astype(float), axis=0)
    output = {
        'residual_continuation': continuation,
        'crowding_failed_trend': crowding,
        'isolated_liquidity_reversal': reversal,
    }
    controls = {'skip_momentum_168', 'funding_sum_168', 'funding_momentum_168', 'residual_reversal_24'}
    output.update(factors(panel, eligible, [spec for spec in definitions() if spec['id'] in controls]))
    output['negative_funding_sum_168'] = -output.pop('funding_sum_168')
    return ({key: value.replace([np.inf, -np.inf], np.nan).where(eligible)
             for key, value in output.items()}, returns.rolling(720).std(), beta, breadth)


def funding_carry_scores(panel, eligible):
    """The fixed negative funding control, shared with incremental execution."""
    _, cumulative = settled_funding(panel, eligible.index)
    return -funding_sum(cumulative.reindex_like(eligible), 168).where(eligible)


def signed_targets(scores, volatility, beta, settings, *, initial_state=None, return_state=False):
    """Zero-information dates liquidate rather than rank arbitrary tied assets."""
    informative = scores.nunique(axis=1).ge(settings['minimum_distinct_scores'])
    rank = scores.rank(axis=1, pct=True).where(informative, axis=0)
    target = construct_targets(rank, volatility, beta, method=settings['method'],
        k=settings['k'], gross=settings['gross'], rebalance_days=settings['rebalance_days'],
        initial_state=initial_state, return_state=return_state)
    continuation = None
    if return_state:
        target, continuation = target
    ordinal = (initial_state or {}).get('ordinal', 0)
    scheduled = (np.arange(len(target)) + ordinal) % settings['rebalance_days'] == 0
    preceding = target.shift()
    if initial_state and len(target):
        preceding.iloc[0] = pd.Series(initial_state['previous']).reindex(target.columns).to_numpy()
    changed = target.ne(preceding).any(axis=1)
    result = target.loc[scheduled | changed]
    if return_state:
        continuation['ordinal'] = ordinal + len(target)
        return result, continuation
    return result


def frictional_screen(targets, panel, start, end, *, fee_rate, slippage_bps):
    """Daily open-to-open notional approximation, not a margin account.

    Weights drift with observed price returns between the fixed rebalance dates;
    transaction costs reduce wealth at rebalance and terminal liquidation. Funding
    uses each observed event's settlement mark, not its daily close. Entry-notional
    collateral, lot rounding, capacity and order rejection belong to account replay.
    Missing held-asset prices or settlement marks reject this approximation.
    """
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    opens = panel.field('open')
    times = pd.date_range(start, end, freq='D')
    if times[-1] != end:
        raise ValueError('daily screen requires midnight UTC boundaries')
    terminal_close = panel.field('close').loc[end-pd.Timedelta(hours=1)]
    opens = pd.concat([opens.loc[opens.index < end], terminal_close.to_frame(end).T])
    aligned = targets.reindex(columns=opens.columns, fill_value=0.).reindex(
        times[:-1]-pd.Timedelta(hours=1), method='ffill')
    holdings = pd.Series(0., index=opens.columns)
    wealth = 1.
    fee = fee_rate + slippage_bps / 10000
    records, contributions = [], []
    for now, later in zip(times[:-1], times[1:]):
        prices = opens.loc[now]
        next_prices = opens.loc[later]
        requested = aligned.loc[now-pd.Timedelta(hours=1)]
        if not np.isfinite(requested.to_numpy()).all():
            raise ValueError('targets must include explicit cash weights')
        change_date = now == start or now-pd.Timedelta(hours=1) in targets.index
        opening_cost, turnover = 0., 0.
        units = holdings.copy()
        if change_date:
            traded = requested - holdings
            turnover = float(traded.abs().sum())
            opening_cost = turnover * fee
            units = requested.copy()
        active = units.ne(0)
        if not prices[active].gt(0).all() or not next_prices[active].gt(0).all():
            raise ValueError('held screen asset has no positive observed open')
        pnl = units * (next_prices / prices - 1).fillna(0)
        funding_pnl = pd.Series(0., index=opens.columns)
        for symbol in opens.columns[active]:
            events = panel.funding[symbol]
            # An opening settlement belongs to inherited inventory, not new units.
            opening = events.loc[events.timestamp.eq(now)]
            inside = events.loc[events.timestamp.gt(now) & events.timestamp.lt(later)]
            if opening.mark.isna().any() or inside.mark.isna().any():
                raise ValueError('observed funding settlement has no mark')
            funding_pnl[symbol] = -units[symbol] / prices[symbol] * float((inside.rate*inside.mark).sum())
        # Opening settlements on positions exited at this open must also be paid.
        for symbol in opens.columns[holdings.ne(0)]:
            events = panel.funding[symbol]
            opening = events.loc[events.timestamp.eq(now)]
            if opening.mark.isna().any():
                raise ValueError('opening funding settlement has no mark')
            funding_pnl[symbol] -= holdings[symbol] / prices[symbol] * float((opening.rate*opening.mark).sum())
        gross = float(pnl.sum())
        funding_return = float(funding_pnl.sum())
        net = gross + funding_return - opening_cost
        terminal_cost = 0.
        if later == end:
            for symbol in opens.columns[active]:
                events = panel.funding[symbol]
                terminal = events.loc[events.timestamp.eq(later)]
                if terminal.mark.isna().any():
                    raise ValueError('terminal funding settlement has no mark')
                value = -units[symbol] / prices[symbol] * float((terminal.rate*terminal.mark).sum())
                funding_pnl[symbol] += value
                funding_return += value
                net += value
            terminal_cost = float((units * (next_prices/prices).fillna(1)).abs().sum()) * fee
            net -= terminal_cost
        if 1 + net <= 0:
            raise ValueError('notional screen exhausted wealth; account return unavailable')
        contributions.append(dict(timestamp=now, **((pnl+funding_pnl)*wealth).to_dict()))
        records.append(dict(timestamp=now, gross_return=gross, funding_return=funding_return,
            trading_cost=opening_cost+terminal_cost, turnover=turnover,
            net_return=net, nav=wealth*(1+net), gross_exposure=float(units.abs().sum()),
            net_exposure=float(units.sum())))
        wealth *= 1 + net
        holdings = units * (next_prices/prices).fillna(1) / (1+net)
    return pd.DataFrame(records).set_index('timestamp'), pd.DataFrame(contributions).set_index('timestamp')
