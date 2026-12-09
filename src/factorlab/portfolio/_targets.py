"""Long-only target kernel; experimental candidate enumeration stays in research."""
import numpy as np
import pandas as pd


METHODS = ('equal', 'risk_adjusted', 'inverse_volatility', 'rank_buffer',
           'notional_neutral', 'beta_neutral', 'risk_budget')


def construct_long_only_targets(scores, volatility, *, method, k, gross=.8,
                                rebalance_days=1, exit_buffer=0, minimum_holding_days=0,
                                weight_change_threshold=0., max_adjustment=1.):
    """Apply long-only holding and allocation controls to close-known inputs."""
    values = scores.to_numpy(dtype=float)
    vol = volatility.reindex_like(scores).to_numpy(dtype=float)
    times = scores.index.as_unit('ns').asi8
    day = pd.Timedelta(days=1).value
    previous = np.zeros(values.shape[1])
    entered = np.zeros(values.shape[1], dtype=np.int64)
    rows = np.empty_like(values)
    last_rebalance = None
    inverse_risk = method in ('risk_adjusted', 'inverse_volatility')
    for i, score in enumerate(values):
        observed = ~np.isnan(score)
        previous = np.where(observed, previous, 0.)
        if last_rebalance is not None and times[i]-last_rebalance < rebalance_days*day:
            rows[i] = previous
            continue
        last_rebalance = times[i]
        usable = observed.copy()
        if inverse_risk:
            usable &= vol[i] > 0
        indices = np.flatnonzero(usable)
        ranking = indices[np.argsort(-score[indices], kind='stable')]
        target = np.zeros(values.shape[1])
        if len(ranking) >= k:
            held = previous[ranking] > 0
            young = held & (times[i]-entered[ranking] < minimum_holding_days*day)
            buffered = held & ~young & (np.arange(len(ranking)) < k+exit_buffer)
            selected = list(ranking[young])+list(ranking[buffered])
            selected = selected[:k]
            selected += [s for s in ranking if s not in selected][:k-len(selected)]
            selected = np.asarray(selected, dtype=int)
            weights = np.full(len(selected), 1./len(selected))
            if inverse_risk:
                weights /= vol[i, selected]
                if method == 'risk_adjusted':
                    chosen = score[selected]
                    ranks = ((chosen[:, None] > chosen).sum(axis=1)
                             +(chosen[:, None] == chosen).sum(axis=1)*.5+.5)/len(chosen)
                    weights *= ranks
                weights /= weights.sum()
            target[selected] = gross*weights
        delta = target-previous
        controlled = np.clip(np.where(np.abs(delta) >= weight_change_threshold, delta, 0.),
                             -max_adjustment, max_adjustment)
        target = np.where(observed, previous+controlled, 0.)
        actual_gross = np.abs(target).sum()
        if actual_gross > gross:
            target *= gross/actual_gross
        opened = (target != 0) & (previous*target <= 0)
        entered[opened] = times[i]
        previous = target
        rows[i] = target
    return pd.DataFrame(rows, index=scores.index, columns=scores.columns)
