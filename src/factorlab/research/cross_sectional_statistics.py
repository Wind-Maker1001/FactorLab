"""Daily cross-sectional diagnostics with calendar-preserving inference."""
import numpy as np
import pandas as pd

from factorlab.metrics.robustness import RobustnessOptions, holm_adjust, mean_uncertainty


def daily_diagnostics(scores, labels, *, min_assets, groups):
    """IC and descriptive equal-capital group returns on real paired assets.

    Missing labels reduce observed coverage, never admission-time eligibility.
    Group membership is defined from scores before label availability is tested;
    a group with any missing outcome has a missing return, not survivor returns.
    Ties remain together through average-rank quantile assignment.
    """
    labels = labels.reindex_like(scores)
    rows, previous = [], None
    for timestamp, signal in scores.iterrows():
        observed = signal.dropna()
        outcome = labels.loc[timestamp]
        paired = observed.index[outcome.reindex(observed.index).notna()]
        valid = len(paired) >= min_assets
        row = dict(timestamp=timestamp, signal_assets=len(observed), label_assets=len(paired),
                   coverage=len(paired)/len(observed) if len(observed) else np.nan,
                   ic=np.nan, rank_ic=np.nan, top_bottom=np.nan, monotonicity=np.nan,
                   turnover=np.nan)
        bucket = ((observed.rank(method='average', pct=True) * groups)
                  .apply(np.ceil).clip(1, groups).astype(int))
        for number in range(1, groups+1):
            names = bucket.index[bucket == number]
            values = outcome.reindex(names)
            row[f'group_{number}'] = (float(values.mean()) if len(names) and values.notna().all()
                                      and len(observed) >= min_assets else np.nan)
        if valid:
            x, y = observed.loc[paired], outcome.loc[paired]
            if x.nunique() > 1 and y.nunique() > 1:
                row['ic'] = x.corr(y)
                row['rank_ic'] = x.rank().corr(y.rank())
        top = bucket.index[bucket == groups]
        weights = pd.Series(1/len(top), index=top) if len(top) else pd.Series(dtype=float)
        if len(observed) >= min_assets:
            if previous is not None:
                names = weights.index.union(previous.index)
                row['turnover'] = float((weights.reindex(names, fill_value=0)
                    - previous.reindex(names, fill_value=0)).abs().sum()/2)
            previous = weights
            returns = pd.Series([row[f'group_{n}'] for n in range(1, groups+1)],
                                index=range(1, groups+1))
            if returns.notna().all():
                row['top_bottom'] = row[f'group_{groups}'] - row['group_1']
                row['monotonicity'] = (returns.rank().corr(pd.Series(range(1, groups+1),
                    index=returns.index)) if returns.nunique() > 1 else np.nan)
        else:
            # No observation is not a synthetic cash rebalance.
            previous = None
        rows.append(row)
    return pd.DataFrame(rows).set_index('timestamp')


def summarize(daily, *, horizon_days, identity, inference, signal_dates=None):
    """HAC and MBB retain unobserved daily calendar slots."""
    options = RobustnessOptions(holding_days=horizon_days, **inference)
    rows = []
    for metric in ('ic', 'rank_ic', 'top_bottom'):
        values = daily[metric]
        evidence = mean_uncertainty(values.to_numpy(), signal_dates=len(values) if signal_dates is None else signal_dates,
                                    options=options, identity=f'{identity}/{metric}')
        valid = values.dropna()
        rows.append(dict(metric=metric, **evidence,
            positive_fraction=float(valid.gt(0).mean()) if len(valid) else np.nan,
            icir=float(valid.mean()/valid.std()) if len(valid)>1 and valid.std()>0 else np.nan,
            mean_signal_assets=float(daily.signal_assets.mean()),
            mean_label_coverage=float(daily.coverage.mean()),
            mean_monotonicity=float(daily.monotonicity.mean()),
            mean_rank_membership_turnover=float(daily.turnover.mean())))
    return rows


def adjust_family(summary, family_size):
    """Failed/missing tests do not reduce the predeclared comparison family."""
    result = pd.DataFrame(summary)
    result['holm_p_value'] = holm_adjust(result.hac_p_value, family_size=family_size)
    return result


def train_direction(daily):
    """Orientation comes solely from the supplied matured training diagnostics."""
    value = daily.rank_ic.mean()
    return 1 if pd.notna(value) and value > 0 else -1 if pd.notna(value) and value < 0 else 0
