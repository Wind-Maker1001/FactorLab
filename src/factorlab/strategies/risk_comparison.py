"""Frozen-account entry-budget comparison using the shared execution engine."""
from io import StringIO

import numpy as np
import pandas as pd

from factorlab.errors import SchemaError
from factorlab.strategies.real_comparison import NAMES



def budget_signals(signals, budget):
    """Scale original positive entry targets, preserving exits and hold intents."""
    if not np.isfinite(budget) or not 0 < budget <= 1:
        raise SchemaError('entry budget must be within (0, 1]')
    result = {name: frame.copy(deep=True) for name, frame in signals.items()}
    for frame in result.values():
        positive = frame.target_weight.gt(0)
        frame.loc[positive, 'target_weight'] *= budget
    return result


def observations(result, sample, scenario, budget, initial_cash):
    rows = []
    for name in NAMES:
        leg, stats = result['legs'][name], result['summary'][name]
        nav = leg['nav']
        costs = stats['total_transaction_cost'] / initial_cash
        rows.append(dict(symbol=sample['symbol'], year=sample['year'], industry=sample['industry'],
            scenario=scenario, budget=budget, strategy=name, **stats,
            average_capital_exposure=float((nav.market_value / nav.portfolio_value).mean()),
            maximum_capital_exposure=float((nav.market_value / nav.portfolio_value).max()),
            holding_sessions=int(nav.shares.gt(0).sum()), sessions=len(nav),
            cost_to_initial_capital=costs,
            same_fill_gross_contribution=stats['cumulative_return'] + costs,
            no_fill=leg['trades'].empty,
            cash_constraint_rejections=int(leg['rejections'].reason.eq('cash_constraint').sum())))
    return rows


def paired_tables(frame):
    """Same-account benchmark contrasts; all cross-account inference is descriptive."""
    keys = ['scenario', 'symbol', 'year']
    cols = ['cumulative_return', 'maximum_drawdown', 'average_capital_exposure',
            'cost_to_initial_capital', 'same_fill_gross_contribution']
    benchmark = frame.loc[frame.strategy.eq('buy_hold'), keys + cols].rename(
        columns={c: 'benchmark_' + c for c in cols})
    pairs = frame.merge(benchmark, on=keys, validate='many_to_one')
    for col in cols:
        pairs['paired_' + col] = pairs[col] - pairs['benchmark_' + col]
    pairs['cost_reverses_pair_sign'] = (
        pairs.paired_cumulative_return.gt(0) != pairs.paired_same_fill_gross_contribution.gt(0))
    pairs['cost_reverses_absolute_sign'] = (
        pairs.cumulative_return.gt(0) != pairs.same_fill_gross_contribution.gt(0))
    metrics = {c: 'mean' for c in ['paired_' + c for c in cols]}
    metrics.update(cost_reverses_pair_sign='sum', cost_reverses_absolute_sign='sum', no_fill='sum',
                   annualized_volatility='mean', sharpe_ratio='mean', maximum_drawdown='mean',
                   calmar_ratio='mean', maximum_capital_exposure='mean')
    contrasts = pairs.groupby(['scenario', 'strategy']).agg(metrics).reset_index()
    security = pairs.groupby(['scenario', 'strategy', 'symbol']).agg(
        mean_return=('cumulative_return', 'mean'),
        mean_paired_return=('paired_cumulative_return', 'mean'),
        mean_paired_drawdown=('paired_maximum_drawdown', 'mean')).reset_index()
    leave = []
    for (scenario, strategy), group in security.groupby(['scenario', 'strategy']):
        for symbol in group.symbol:
            others = group.loc[group.symbol.ne(symbol)]
            leave.append(dict(scenario=scenario, strategy=strategy, excluded_symbol=symbol,
                securities=len(others), mean_return=others.mean_return.mean(),
                mean_paired_return=others.mean_paired_return.mean(),
                mean_paired_drawdown=others.mean_paired_drawdown.mean()))
    return dict(paired_accounts=pairs, contrasts=contrasts, security_means=security,
                paired_leave_one_security_out=pd.DataFrame(leave))


def match_original(result, folder):
    """Compare actual legacy signal, fill, rejection and NAV values after CSV IO."""
    for name in NAMES:
        frames = dict(signals=result['signals'][name], **result['legs'][name])
        for kind in ('signals', 'nav', 'trades', 'rejections'):
            old = pd.read_csv(folder / f'{name}_{kind}.csv', float_precision='round_trip')
            new = pd.read_csv(StringIO(frames[kind].to_csv(index=False)), float_precision='round_trip')
            pd.testing.assert_frame_equal(new, old, check_dtype=False, rtol=1e-12, atol=1e-9)


