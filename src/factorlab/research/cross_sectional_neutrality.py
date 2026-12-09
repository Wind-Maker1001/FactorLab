"""Paired inference and event-time exposure evidence for the remediation study."""
import hashlib
import math

import numpy as np
import pandas as pd

from factorlab.metrics.risk import compound_nav, downside_rms, nav_drawdowns, sample_beta
from factorlab.metrics.robustness import holm_adjust, mean_uncertainty
from factorlab.research.monte_carlo import _loss_tail


CASES = ('base', 'double_cost', 'execution_stress', 'adverse_funding')
SIGNED_METHODS = ('notional_neutral', 'beta_neutral', 'risk_budget')


def comparison_family():
    """Declare comparisons without consuming validation or test outcomes."""
    contrasts = []
    for rank in range(1, 5):
        contrasts.append(('original_vs_repaired', f'A-rank-{rank}', f'original-rank-{rank}'))
        contrasts.append(('selection_policy', f'B-rank-{rank}', f'A-rank-{rank}'))
    contrasts.extend([('notional_vs_cash', 'method-notional_neutral', 'cash'),
                      ('beta_vs_cash', 'method-beta_neutral', 'cash')])
    for method in SIGNED_METHODS:
        track = 'method-'+method
        contrasts.append(('signed_vs_longonly', track, track+'-longonly'))
        for control in ('equal', 'inverse_volatility'):
            contrasts.append(('signed_vs_grossmatched', track, track+'-gross-'+control))
    return [dict(id=f'{category}/{left}/{right}/{case}/{metric}', category=category,
                 case=case, left=left, right=right, metric=metric)
            for category, left, right in contrasts for case in CASES
            for metric in ('mean_return', 'sharpe_diff')]


def performance(returns, market=None):
    """365-day annualization for the original crypto daily observation unit."""
    r = np.asarray(returns, dtype=float)
    if not np.isfinite(r).all():
        return dict(status='NONINVESTABLE_OR_MISSING', days=len(r))
    nav = compound_nav(r)
    drawdown = nav_drawdowns(nav)
    std = r.std(ddof=1) if len(r) > 1 else np.nan
    downside = downside_rms(r)
    annual = nav[-1]**(365/len(r))-1 if nav[-1] > 0 else -1.
    loss_var, loss_es = _loss_tail(-r, .95)
    var = -loss_var
    result = dict(status='OK', days=len(r), net_return=float(nav[-1]-1),
        annual_return=float(annual), max_drawdown=float(-drawdown.min()),
        sharpe=float(r.mean()/std*np.sqrt(365)) if std else None,
        sortino=float(r.mean()/downside*np.sqrt(365)) if downside else None,
        calmar=float(annual/-drawdown.min()) if drawdown.min() else None,
        var_95=var, cvar_95=-loss_es)
    if market is not None:
        m = np.asarray(market, dtype=float)
        joint = np.isfinite(m)
        result['market_beta'] = (sample_beta(r[joint], m[joint], np.var(m[joint], ddof=1))
                                 if joint.sum() > 1 and np.var(m[joint]) else None)
    return result


def _sharpe_parts(values):
    observed = np.isfinite(values)
    r = values[observed]
    mean, std = r.mean(), r.std(ddof=0)
    if std == 0:
        # CASH is the declared zero-risk reference, not an estimated ratio.
        if np.count_nonzero(r) == 0:
            return 0., np.zeros(len(r))
        return np.nan, np.full(len(r), np.nan)
    ratio = mean/std*np.sqrt(365)
    influence = np.sqrt(365)*((r-mean)/std-mean*((r-mean)**2-std**2)/(2*std**3))
    return float(ratio), influence


def paired_inference(left, right, *, options, identity, metric):
    """HAC influence-function Sharpe inference and paired moving calendar blocks."""
    if not left.index.equals(right.index):
        raise ValueError('paired calendars differ')
    if left.index.has_duplicates or not left.index.is_monotonic_increasing:
        raise ValueError('paired calendar must be unique and sorted')
    calendar = pd.date_range(left.index.min(), left.index.max(), freq='D')
    x, y = left.reindex(calendar).to_numpy(float), right.reindex(calendar).to_numpy(float)
    jointly_observed = np.isfinite(x) & np.isfinite(y)
    x[~jointly_observed] = np.nan
    y[~jointly_observed] = np.nan
    if metric == 'mean_return':
        return mean_uncertainty(x-y, signal_dates=len(left), options=options, identity=identity)
    if metric != 'sharpe_diff':
        raise ValueError('unknown paired metric')
    sx, ix = _sharpe_parts(x)
    sy, iy = _sharpe_parts(y)
    effect = sx-sy
    values = np.full(len(calendar), np.nan)
    values[jointly_observed] = effect+ix-iy
    result = mean_uncertainty(values, signal_dates=len(left), options=options,
                              identity=identity)
    result['mean'] = effect
    result['estimand'] = 'ANNUALIZED_SHARPE_DIFFERENCE'
    result['cash_ratio_convention'] = 'ZERO_REFERENCE_FOR_IDENTICALLY_ZERO_RETURNS'
    seed = int.from_bytes(hashlib.sha256((str(options.random_seed)+'\n'+identity).encode()).digest()[:4], 'big')
    rng = np.random.default_rng(seed)
    block = options.bootstrap_block_days
    if len(x) < block:
        result.update(bootstrap_status='INSUFFICIENT_CALENDAR', bootstrap_valid_repetitions=0,
                      bootstrap_ci_lower=np.nan, bootstrap_ci_upper=np.nan)
        return result
    offsets = np.arange(block)
    draws = np.full(options.bootstrap_repetitions, np.nan)
    for i in range(len(draws)):
        starts = rng.integers(0, len(x)-block+1, size=math.ceil(len(x)/block))
        indices = (starts[:, None]+offsets).reshape(-1)[:len(x)]
        bx, by = x[indices], y[indices]
        if np.isfinite(bx).sum() >= 2:
            draws[i] = _sharpe_parts(bx)[0]-_sharpe_parts(by)[0]
    valid = draws[np.isfinite(draws)]
    result['bootstrap_valid_repetitions'] = len(valid)
    if len(valid) >= .95*len(draws):
        tail = (1-options.confidence_level)/2
        lo, hi = np.quantile(valid, [tail, 1-tail])
        result.update(bootstrap_status='OK', bootstrap_ci_lower=float(lo), bootstrap_ci_upper=float(hi))
    else:
        result.update(bootstrap_status='INSUFFICIENT_VALID_REPETITIONS',
                      bootstrap_ci_lower=np.nan, bootstrap_ci_upper=np.nan)
    return result


def compare_tracks(tracks, family, options):
    rows = []
    for hypothesis in family:
        case = hypothesis['case']
        left = tracks[(hypothesis['left'], case)]
        right = (pd.Series(0., index=left.index) if hypothesis['right'] == 'cash'
                 else tracks[(hypothesis['right'], case)])
        rows.append(dict(**hypothesis, **paired_inference(left, right, options=options,
            identity=hypothesis['id'], metric=hypothesis['metric'])))
    result = pd.DataFrame(rows)
    result['holm_p_value'] = holm_adjust(result.hac_p_value, family_size=len(family))
    return result


def exposure_episodes(frame, column, tolerance):
    """Durations are measured on the complete hourly observed account grid."""
    known = frame[column].notna()
    flagged = frame[column].abs().gt(tolerance) & known
    starts = flagged & ~flagged.shift(fill_value=False)
    groups = starts.cumsum()
    lengths = flagged[flagged].groupby(groups[flagged]).size()
    return dict(observations=len(frame), known_observations=int(known.sum()),
                unavailable_observations=int((~known).sum()),
                deviating_observations=int(flagged.sum()),
                frequency=float(flagged.sum()/known.sum()) if known.any() else None,
                unknown_intervals_break_episodes=True, episodes=len(lengths),
                maximum_hours=int(lengths.max()) if len(lengths) else 0,
                total_hours=int(flagged.sum()))


def realized_exposure(target, fills, snapshots, beta, prices, *, delay_bars=0):
    """Reconstruct signed quantities at each recorded post-open account snapshot.

    Funding and intermediate fill events retain their original records; this
    hourly estimator does not reinterpret an intrabar transient as a full hour.
    """
    states = snapshots.loc[snapshots.phase.eq('open')].copy()
    states['timestamp'] = pd.to_datetime(states.timestamp, utc=True)
    states = states.set_index('timestamp')
    symbols = list(prices.columns)
    grid = states.index
    signed_fills = fills.copy()
    signed_fills['timestamp'] = pd.to_datetime(signed_fills.timestamp, utc=True)
    signed_fills['signed_quantity'] = signed_fills.quantity*np.where(signed_fills.side.eq('BUY'), 1., -1.)
    changes = signed_fills.pivot_table(index='timestamp', columns='symbol', values='signed_quantity', aggfunc='sum')
    # Reindex after accumulating all fills, including those between grid marks.
    union = changes.index.union(grid).sort_values()
    quantity = changes.reindex(index=union, columns=symbols, fill_value=0.).fillna(0.).cumsum().reindex(grid)
    marks = prices.reindex(index=grid, columns=symbols)
    weights = quantity*marks
    weights = weights.div(states.equity, axis=0)
    historical_beta = beta.reindex(beta.index.union(grid)).sort_index().ffill().shift(1).reindex(grid)
    product = weights*historical_beta
    unknown = (weights.ne(0.) & historical_beta.isna()).any(axis=1)
    actual_beta = product.sum(axis=1).mask(unknown)
    execution_grid = prices.index
    target = target.loc[(target.index >= grid[0]-pd.Timedelta(hours=1)) &
                        (target.index <= grid[-1])]
    positions = execution_grid.searchsorted(target.index, side='right')+delay_bars
    available = positions < len(execution_grid)
    scheduled = target.iloc[np.flatnonzero(available)].copy()
    scheduled.index = execution_grid[positions[available]]
    prior = target.loc[target.index < grid[0]]
    first = execution_grid.searchsorted(grid[0])+delay_bars
    if len(prior) and first < len(execution_grid) and execution_grid[first] not in scheduled.index:
        scheduled.loc[execution_grid[first]] = prior.iloc[-1]
    schedule_grid = scheduled.index.union(grid).sort_values()
    requested = scheduled.reindex(schedule_grid).ffill().reindex(grid).fillna(0.)
    target_beta = (requested*historical_beta).sum(axis=1).mask((requested.ne(0)&historical_beta.isna()).any(axis=1))
    result = pd.DataFrame(dict(target_gross=requested.abs().sum(axis=1), target_net=requested.sum(axis=1),
        actual_gross=states.gross/states.equity, actual_net=states.net_notional/states.equity,
        target_beta=target_beta, actual_beta=actual_beta,
        beta_estimate_unavailable=unknown,
        target_long=requested.clip(lower=0).sum(axis=1),
        target_short=-requested.clip(upper=0).sum(axis=1),
        actual_long=weights.clip(lower=0).sum(axis=1), actual_short=-weights.clip(upper=0).sum(axis=1),
        concentration_hhi=weights.pow(2).sum(axis=1), max_absolute_weight=weights.abs().max(axis=1),
        reserved_utilization=states.reserved_utilization))
    result['long_unfilled_weight'] = (requested.clip(lower=0)-weights.clip(lower=0)).clip(lower=0).sum(axis=1)
    result['short_unfilled_weight'] = ((-requested.clip(upper=0))-(-weights.clip(upper=0))).clip(lower=0).sum(axis=1)
    result['net_tracking_error'] = result.actual_net-result.target_net
    result['beta_tracking_error'] = result.actual_beta-result.target_beta
    return result
