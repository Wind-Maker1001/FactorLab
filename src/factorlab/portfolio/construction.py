"""Causal cross-sectional target construction; execution remains in PaperBroker."""
import numpy as np
import pandas as pd

from ._targets import METHODS, construct_long_only_targets


def _allocate(rankings, previous, entered, now, day, count, buffer, holding):
    """Allocate competing claims before jointly refilling unoccupied slots."""
    claims = []
    ranks = [{symbol: rank for rank, symbol in enumerate(ranking)}
             for ranking in rankings]
    for side, ranking in enumerate(rankings):
        sign = 1 if side == 0 else -1
        for rank, symbol in enumerate(ranking):
            held = previous[symbol]*sign > 0
            young = held and now-entered[symbol] < holding*day
            buffered = held and rank < count+buffer
            priority = 0 if young else 1 if buffered else 2
            strength = ranks[1-side][symbol]-rank
            claims.append((priority, -strength, side, rank, symbol))
    selected = [[], []]
    occupied = set()
    for _, _, side, _, symbol in sorted(claims):
        if len(selected[side]) < count and symbol not in occupied:
            selected[side].append(symbol)
            occupied.add(symbol)
    return [np.asarray(side, dtype=int) for side in selected]


def _neutralize(weights, exposure):
    """Restore neutrality by reducing side budgets, never increasing a name."""
    result = weights.copy()
    long = result > 0
    short = result < 0
    left = float(result[long] @ exposure[long])
    right = float(-result[short] @ exposure[short])
    if not long.any() or not short.any():
        return np.zeros_like(result)
    if left*right <= 0:
        return np.zeros_like(result)
    if abs(left) > abs(right):
        result[long] *= right/left
    else:
        result[short] *= left/right
    return result


def _joint_control(previous, target, exposure, threshold, adjustment):
    delta = target-previous
    active = np.abs(delta) >= threshold
    lower = np.where(active, np.maximum(np.minimum(delta, 0.), -adjustment), 0.)
    upper = np.where(active, np.minimum(np.maximum(delta, 0.), adjustment), 0.)
    change = np.clip(delta, lower, upper)
    # Zero change is feasible because the mandatory-exit baseline is neutral.
    # Correct clipped deltas jointly within their original directional bounds.
    for _ in range(len(delta)+1):
        residual = float(change @ exposure)
        if abs(residual) <= 1e-12:
            break
        direction = -np.sign(residual)*exposure
        free = ((direction > 0) & (change < upper)) | ((direction < 0) & (change > lower))
        correction = -residual/(exposure[free] @ exposure[free])
        change[free] = np.clip(change[free]+correction*exposure[free],
                               lower[free], upper[free])
    return previous+change


def construct_targets(scores, volatility, beta, *, method, k, gross=.8,
                      rebalance_days=1, exit_buffer=0, minimum_holding_days=0,
                      weight_change_threshold=0., max_adjustment=1.,
                      initial_state=None, return_state=False):
    """Construct exclusive buffered sides with hard contemporaneous neutrality.

    Shortage reduces both counts and scales budgets by feasible K / requested K.
    Mandatory legality exits and their risk-reducing neutrality adjustment take
    precedence over holding, scheduling, thresholds and adjustment limits.
    Beta inputs are the supplied causal estimates, not forecast replacements.
    Neutral methods accept JSON-serializable initial_state from return_state=True
    to continue the same calendar and holding controls across event batches.
    """
    if method not in METHODS or k < 1 or not 0 < gross <= 1:
        raise ValueError('invalid portfolio definition')
    if rebalance_days < 1 or minimum_holding_days < 0 or exit_buffer < 0:
        raise ValueError('invalid holding controls')
    if not 0 <= weight_change_threshold <= 1 or not 0 < max_adjustment <= 1:
        raise ValueError('invalid target adjustment controls')
    if method not in ('notional_neutral', 'beta_neutral', 'risk_budget'):
        if initial_state is not None or return_state:
            raise ValueError('portfolio continuation requires a neutral method')
        return construct_long_only_targets(
            scores, volatility, method=method, k=k, gross=gross,
            rebalance_days=rebalance_days, exit_buffer=exit_buffer,
            minimum_holding_days=minimum_holding_days,
            weight_change_threshold=weight_change_threshold, max_adjustment=max_adjustment)
    # Canonical working order makes ranking ties and all floating reductions
    # independent of the caller's column traversal order.
    columns = sorted(scores.columns)
    canonical = scores.reindex(columns=columns)
    values = canonical.to_numpy(dtype=float)
    vol = volatility.reindex_like(canonical).to_numpy(dtype=float)
    betas = beta.reindex_like(canonical).to_numpy(dtype=float)
    times = scores.index.as_unit('ns').asi8
    day = pd.Timedelta(days=1).value
    continuation = initial_state or {}
    previous = np.asarray([continuation.get('previous', {}).get(s, 0.) for s in columns])
    entered = np.asarray([continuation.get('entered', {}).get(s, 0) for s in columns], dtype=np.int64)
    rows = np.empty_like(values)
    last_rebalance = continuation.get('last_rebalance')
    for i, score in enumerate(values):
        usable = np.isfinite(score)
        if method == 'risk_budget':
            usable &= np.isfinite(vol[i]) & (vol[i] > 0)
        if method == 'beta_neutral':
            usable &= np.isfinite(betas[i])
        exposure = np.where(usable, betas[i], 0.) if method == 'beta_neutral' else np.ones(len(columns))
        baseline = _neutralize(np.where(usable, previous, 0.), exposure)
        count = min(k, int(usable.sum())//2)
        budget = gross*count/k
        baseline_gross = np.abs(baseline).sum()
        if baseline_gross > budget:
            baseline *= budget/baseline_gross
        if count == 0:
            target = np.zeros(len(columns))
        elif last_rebalance is not None and times[i]-last_rebalance < rebalance_days*day:
            target = baseline
        else:
            last_rebalance = times[i]
            indices = np.flatnonzero(usable)
            rankings = [indices[np.argsort(-score[indices], kind='stable')],
                        indices[np.argsort(score[indices], kind='stable')]]
            sides = _allocate(rankings, baseline, entered, times[i], day,
                              count, exit_buffer, minimum_holding_days)
            target = np.zeros(len(columns))
            weights = []
            for selected in sides:
                weight = 1/vol[i, selected] if method == 'risk_budget' else np.ones(count)
                weights.append(weight/weight.sum())
            budgets = [budget/2, budget/2]
            if method == 'beta_neutral':
                left, right = [float(weight @ betas[i, selected])
                               for selected, weight in zip(sides, weights)]
                budgets = ([budget*right/(left+right), budget*left/(left+right)]
                           if left*right > 0 else [0., 0.])
            for selected, weight, side_budget, sign in zip(sides, weights, budgets, [1, -1]):
                target[selected] = sign*side_budget*weight
            if not target.any():
                baseline[:] = 0.
            target = _joint_control(baseline, target, exposure,
                                    weight_change_threshold, max_adjustment)
        actual_gross = np.abs(target).sum()
        if actual_gross > gross:
            target *= gross/actual_gross
        opened = (target != 0) & (previous*target <= 0)
        entered[opened] = times[i]
        previous = target
        rows[i] = target
    result = pd.DataFrame(rows, index=scores.index, columns=columns).reindex(columns=scores.columns)
    if return_state:
        return result, dict(previous=dict(zip(columns, previous.tolist())),
                            entered=dict(zip(columns, entered.tolist())),
                            last_rebalance=int(last_rebalance) if last_rebalance is not None else None)
    return result


def rank_valid(records, limit):
    return sorted((r for r in records if r['fully_liquidated'] and not r['default']),
                  key=lambda r: (-r['net_return'], r['id']))[:limit]



def compare_targets(old, new, beta, *, k, signed, windows):
    """Compare complete inherited paths, with decision-time exposure diagnostics."""
    if not old.index.equals(new.index) or not old.columns.equals(new.columns):
        raise ValueError('target axes differ')
    a, b = old.to_numpy(), new.to_numpy()
    changed = (a != b).any(axis=1)
    rows = []
    for name, frame in [('old', old), ('new', new)]:
        values = frame.to_numpy()
        long = (values > 0).sum(axis=1)
        short = (values < 0).sum(axis=1)
        active = (values != 0).any(axis=1)
        shortage = active & ((long < k) | (short < k)) if signed else active & (long < k)
        exposure = frame.mul(beta.reindex_like(frame)).sum(axis=1, min_count=1)
        for period, window in dict(full=None, **windows).items():
            mask = np.ones(len(frame), dtype=bool) if window is None else (
                (frame.index >= pd.Timestamp(window[0])-pd.Timedelta(hours=1)) & (frame.index < pd.Timestamp(window[1])))
            rows.append(dict(version=name, period=period, dates=int(mask.sum()),
                changed_dates=int(changed[mask].sum()), shortage_dates=[t.isoformat() for t in frame.index[mask & shortage]],
                min_long=int(long[mask].min()) if mask.any() else 0,
                min_short=int(short[mask].min()) if mask.any() else 0,
                max_gross=float(np.abs(values[mask]).sum(axis=1).max()) if mask.any() else 0.,
                max_abs_net=float(np.abs(values[mask].sum(axis=1)).max()) if mask.any() else 0.,
                max_abs_beta=float(exposure.iloc[np.flatnonzero(mask)].abs().max()) if mask.any() else None))
    return changed, rows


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

