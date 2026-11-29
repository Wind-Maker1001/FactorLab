"""Causal cross-sectional target construction; execution remains in PaperBroker."""
import numpy as np
import pandas as pd


METHODS = ('equal', 'risk_adjusted', 'inverse_volatility', 'rank_buffer',
           'notional_neutral', 'beta_neutral', 'risk_budget')


def candidate_registry(contract):
    """Expand the frozen one-at-a-time space without reading outcomes."""
    settings = contract['portfolio']
    candidates = []
    controls = [('rebalance_days', settings['rebalance_days']),
                ('exit_buffer', settings['rank_exit_buffer']),
                ('minimum_holding_days', settings['minimum_holding_days']),
                ('weight_change_threshold', settings['weight_change_threshold']),
                ('max_adjustment', settings['max_adjustment_weight_per_rebalance'])]
    for method in settings['long_only']+settings['long_short']:
        for k in settings['top_k']:
            base = dict(method=method, k=k, gross=settings['target_gross'],
                        rebalance_days=1, exit_buffer=0, minimum_holding_days=0,
                        weight_change_threshold=0., max_adjustment=1.)
            variants = [base]
            for control, values in controls:
                variants.extend(dict(base, **{control: value}) for value in values if value != base[control])
            for variant in variants:
                candidates.append(dict(id=f"{method}-k{k}-v{len(candidates):03d}", parameters=variant))
    return candidates


def construct_targets(scores, volatility, beta, *, method, k, gross=.8,
                      rebalance_days=1, exit_buffer=0, minimum_holding_days=0,
                      weight_change_threshold=0., max_adjustment=1.):
    """Use only contemporaneous inputs and previously requested membership.

    Beta neutrality scales the two side budgets, not the asset forecasts. It
    does not also imply dollar neutrality. Infeasible signed beta budgets stay
    in cash. Holding controls govern targets, never presumed broker fills.
    """
    if method not in METHODS or k < 1 or not 0 < gross <= 1:
        raise ValueError('invalid portfolio definition')
    if rebalance_days < 1 or minimum_holding_days < 0 or exit_buffer < 0:
        raise ValueError('invalid holding controls')
    if not 0 <= weight_change_threshold <= 1 or not 0 < max_adjustment <= 1:
        raise ValueError('invalid target adjustment controls')
    values = scores.to_numpy(dtype=float)
    vol = volatility.reindex_like(scores).to_numpy(dtype=float)
    betas = beta.reindex_like(scores).to_numpy(dtype=float)
    times = scores.index.as_unit('ns').asi8
    day = pd.Timedelta(days=1).value
    previous = np.zeros(values.shape[1])
    entered = np.zeros(values.shape[1], dtype=np.int64)
    rows = np.empty_like(values)
    last_rebalance = None
    signed = method in ('notional_neutral', 'beta_neutral', 'risk_budget')
    inverse_risk = method in ('risk_adjusted', 'inverse_volatility', 'risk_budget')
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
        if method == 'beta_neutral':
            usable &= ~np.isnan(betas[i])
        indices = np.flatnonzero(usable)
        ordered = indices[np.argsort(-score[indices], kind='stable')]
        target = np.zeros(values.shape[1])
        if len(ordered) >= (2*k if signed else k):
            selected_sides = []
            for sign in ([1, -1] if signed else [1]):
                ranking = ordered if sign == 1 else ordered[::-1]
                held = previous[ranking]*sign > 0
                young = held & (times[i]-entered[ranking] < minimum_holding_days*day)
                buffered = held & ~young & (np.arange(len(ranking)) < k+exit_buffer)
                selected = list(ranking[young])+list(ranking[buffered])
                selected = selected[:k]
                selected += [s for s in ranking if s not in selected][:k-len(selected)]
                if selected_sides:
                    # FIXME: Frozen buffer semantics can underfill the short side after overlap removal;
                    # correcting side admission requires a separately identified economic experiment.
                    selected = [s for s in selected if s not in selected_sides[0][0]]
                selected = np.asarray(selected, dtype=int)
                weights = np.full(len(selected), 1./len(selected)) if len(selected) else np.empty(0)
                if inverse_risk and len(weights):
                    weights /= vol[i, selected]
                    if method == 'risk_adjusted':
                        chosen = score[selected]
                        # Average ties, matching Series.rank(pct=True) on selected names.
                        ranks = ((chosen[:, None] > chosen).sum(axis=1)
                                 +(chosen[:, None] == chosen).sum(axis=1)*.5+.5)/len(chosen)
                        weights *= ranks
                    weights /= weights.sum()
                selected_sides.append((selected, weights))
            budgets = [gross/2, gross/2] if signed else [gross]
            if method == 'beta_neutral':
                long_beta, short_beta = [float((weights*betas[i, selected]).sum())
                                         for selected, weights in selected_sides]
                budgets = ([0., 0.] if long_beta*short_beta <= 0 else
                    [gross*short_beta/(long_beta+short_beta), gross*long_beta/(long_beta+short_beta)])
            for (selected, weights), budget, sign in zip(selected_sides, budgets, [1, -1]):
                target[selected] = sign*budget*weights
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
