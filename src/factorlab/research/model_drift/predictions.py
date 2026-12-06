"""Information-time prediction diagnostics; scores are never probabilities by default."""
import math

import numpy as np
import pandas as pd

from factorlab.models.receipts import PredictionReceipt, REUSE, session, utc
from factorlab.research.cross_sectional_statistics import daily_diagnostics


def _metric(value, reason='undefined or insufficient observations'):
    return (dict(value=float(value), status='OK') if pd.notna(value) and math.isfinite(value)
            else dict(value=None, status='NOT_COMPUTABLE', reason=reason))


def _assets(expected_assets):
    assets = tuple(expected_assets)
    if not assets or len(set(assets)) != len(assets) or any(not isinstance(x, str) or not x for x in assets):
        raise ValueError('Unique nonempty expected securities required')
    return sorted(assets)


def _available(receipt, as_of, clock):
    if not isinstance(receipt, PredictionReceipt):
        raise ValueError('PredictionReceipt required')
    cutoff = utc(as_of)
    if clock not in {'ACTUAL', 'REPLAY'}:
        raise ValueError('clock must be ACTUAL or REPLAY')
    if clock == 'REPLAY' and receipt.provenance.qualification != REUSE:
        raise ValueError('Replay clocks require explicit historical reuse qualification')
    frame = receipt.predictions
    column = 'available_at' if clock == 'ACTUAL' else 'replay_available_at'
    known = frame[column].notna() & frame[column].map(lambda t: pd.notna(t) and t <= cutoff)
    # Session dates are not timestamps; a future session cannot enter a current diagnostic.
    known &= frame.date.map(lambda t: t.date() <= cutoff.date())
    return frame.loc[known & frame.status.eq('AVAILABLE')].copy()


def _records(frame):
    result = []
    for timestamp, row in frame.iterrows():
        result.append(dict(date=timestamp.strftime('%Y-%m-%d'), **{
            key: (float(value) if pd.notna(value) and math.isfinite(value) else None)
            for key, value in row.items()}))
    return result


def evaluate_predictions(receipt, labels, *, as_of, expected_assets, window_days,
                         min_assets, groups=5, clock='ACTUAL', horizon_days=1,
                         target_semantics=None, calendar=None):
    """Evaluate only labels whose exit and publication were both known by as_of.

    Labels contain date, symbol, label, label_exit and available_at. Label exit
    and availability are actual timezone-aware instants, not inferred sessions.
    ``target_semantics`` explicitly names the receipt score scale on which error
    and sign accuracy are meaningful; rank/zscore outputs cannot opt into errors.
    The returned daily calendar is the receipt's supplied session calendar.
    """
    for name, value in dict(window_days=window_days, min_assets=min_assets,
                            groups=groups, horizon_days=horizon_days).items():
        if type(value) is not int or value < 1:
            raise ValueError(name + ' must be a positive integer')
    assets = _assets(expected_assets)
    cutoff = utc(as_of)
    available = _available(receipt, cutoff, clock)
    columns = {'date', 'symbol', 'label', 'label_exit', 'available_at'}
    if not columns <= set(labels.columns) or not labels.columns.is_unique:
        raise ValueError('Complete unique label columns required')
    outcomes = labels.copy()
    outcomes['date'] = outcomes.date.map(session)
    if outcomes.duplicated(['date', 'symbol']).any():
        raise ValueError('Duplicate outcome identity; supply one explicit label vintage')
    for column in ('label_exit', 'available_at'):
        outcomes[column] = outcomes[column].map(lambda t: utc(t, optional=True))
    if any(pd.notna(r.label_exit) and pd.notna(r.available_at) and r.available_at < r.label_exit
           for r in outcomes.itertuples()):
        raise ValueError('Outcome publication precedes label exit')
    mature = outcomes.label_exit.map(lambda t: pd.notna(t) and t <= cutoff)
    mature &= outcomes.available_at.map(lambda t: pd.notna(t) and t <= cutoff)
    outcomes = outcomes.loc[mature & outcomes.symbol.isin(assets)].copy()
    outcomes['label'] = pd.to_numeric(outcomes.label, errors='raise').astype(float)
    if np.isinf(outcomes.label).any():
        raise ValueError('Mature labels must be finite or missing')
    supplied = receipt.predictions.date.unique() if calendar is None else pd.DatetimeIndex([session(v) for v in calendar])
    if len(supplied) != len(set(supplied)):
        raise ValueError('Unique evaluation calendar required')
    if calendar is not None and not set(receipt.predictions.date).issubset(set(supplied)):
        raise ValueError('Prediction sessions outside evaluation calendar')
    dates = sorted(t for t in supplied if t.date() <= cutoff.date())
    scores = available.loc[available.symbol.isin(assets)].pivot(index='date', columns='symbol', values='score')
    scores = scores.reindex(index=pd.DatetimeIndex(dates), columns=assets)
    target = outcomes.pivot(index='date', columns='symbol', values='label').reindex_like(scores)
    if not len(scores):
        return dict(status='INSUFFICIENT_DATA', daily=[], rolling=[],
                    metrics={}, clock=clock, qualification=receipt.provenance.qualification,
                    as_of=cutoff.isoformat(), horizon_days=horizon_days)
    daily = daily_diagnostics(scores, target, min_assets=min_assets, groups=groups)
    daily['prediction_coverage'] = daily.signal_assets / len(assets)
    daily['effective_coverage'] = daily.label_assets / len(assets)
    semantics = receipt.provenance.score_semantics
    error_allowed = (target_semantics is not None and target_semantics == semantics
                     and not any(word in semantics.lower() for word in ('rank', 'zscore', 'standardized')))
    if target_semantics is not None and not error_allowed:
        raise ValueError('Error metrics require matching non-rank target-scale semantics')
    daily['rmse'], daily['mae'], daily['direction_accuracy'] = np.nan, np.nan, np.nan
    if error_allowed:
        for date in scores.index:
            valid = scores.loc[date].notna() & target.loc[date].notna()
            if valid.sum() >= min_assets:
                x, y = scores.loc[date, valid], target.loc[date, valid]
                daily.loc[date, 'rmse'] = np.sqrt(np.mean((x-y)**2))
                daily.loc[date, 'mae'] = np.mean(abs(x-y))
                daily.loc[date, 'direction_accuracy'] = np.mean(np.sign(x) == np.sign(y))
    rolling = daily[['ic', 'rank_ic', 'top_bottom', 'prediction_coverage', 'effective_coverage']].rolling(
        window_days, min_periods=window_days).mean()
    rank_std = daily.rank_ic.rolling(window_days, min_periods=window_days).std()
    rolling['icir'] = rolling.rank_ic / rank_std.where(rank_std > 0)
    latest = daily.tail(window_days)
    rank_std = latest.rank_ic.std()
    metrics = {name: _metric(latest[name].mean()) for name in
               ('ic', 'rank_ic', 'top_bottom', 'monotonicity', 'prediction_coverage', 'effective_coverage')}
    metrics['icir'] = _metric(latest.rank_ic.mean()/rank_std if rank_std > 0 else np.nan)
    for name in ('rmse', 'mae', 'direction_accuracy'):
        metrics[name] = _metric(latest[name].mean(), 'no matching target-scale contract' if not error_allowed
                               else 'insufficient mature labels')
    return dict(status='OK' if latest.rank_ic.notna().any() else 'INSUFFICIENT_DATA',
                as_of=cutoff.isoformat(), clock=clock, qualification=receipt.provenance.qualification,
                score_semantics=semantics, horizon_days=horizon_days, daily=_records(daily),
                rolling=_records(rolling), metrics=metrics, available_predictions=len(available),
                mature_labels=int(target.notna().sum().sum()), automatic_actions=False,
                calendar_qualification='EXPLICIT_COMPLETE_CALENDAR' if calendar is not None else 'RECEIPT_SESSIONS_ONLY')


def fit_prediction_reference(receipt, *, min_samples=20, bins=10):
    """Freeze training-only score distribution in its declared score space."""
    from .distributions import fit_reference
    if receipt.provenance.role != 'train':
        raise ValueError('Prediction reference requires a training-role receipt')
    frame = receipt.predictions.set_index(['date', 'symbol'])[['score']]
    identity = receipt.provenance
    return fit_reference(frame, feature_id=identity.model_id + '/' + identity.score_semantics,
        data_id=receipt.receipt_id, train_start=str(frame.index.get_level_values('date').min().date()),
        train_end=str(frame.index.get_level_values('date').max().date()), min_samples=min_samples, bins=bins)


def prediction_distribution(reference, receipt, *, as_of, expected_assets, clock='ACTUAL'):
    """Score drift is descriptive; the reference does not calibrate probabilities."""
    from .distributions import diagnose
    expected = receipt.provenance.model_id + '/' + receipt.provenance.score_semantics
    if reference.to_dict()['feature_id'] != expected:
        raise ValueError('Prediction reference model or score semantics differ')
    frame = _available(receipt, as_of, clock).set_index(['date','symbol'])[['score']]
    return diagnose(reference, frame, expected_assets=expected_assets)


def ensemble_diagnostics(receipts, *, as_of, expected_assets, clock='ACTUAL', weights=None,
                         calendar=None):
    """Compare common available support; fixed weights describe a rank ensemble.

    Contributions are weighted percentile ranks, not expected returns. Coverage
    and pair counts remain explicit when member publication clocks differ.
    """
    if not isinstance(receipts, dict) or not receipts:
        raise ValueError('Named prediction receipts required')
    assets = _assets(expected_assets)
    names = sorted(receipts)
    if weights is None:
        weights = {name: 1/len(names) for name in names}
    if (set(weights) != set(names) or any(not np.isfinite(w) or w < 0 for w in weights.values())
            or not np.isclose(sum(weights.values()), 1)):
        raise ValueError('Fixed nonnegative member weights must sum to one')
    frames = {}
    for name in names:
        frame = _available(receipts[name], as_of, clock)
        frames[name] = frame.loc[frame.symbol.isin(assets)].set_index(['date', 'symbol']).score
    scores = pd.concat(frames, axis=1).sort_index()
    supplied = ({date for receipt in receipts.values() for date in receipt.predictions.date}
                if calendar is None else {session(date) for date in calendar})
    dates = sorted(date for date in supplied if date.date() <= utc(as_of).date())
    scores = scores.reindex(pd.MultiIndex.from_product([dates, assets], names=['date', 'symbol']))
    pairs = []
    for i, left in enumerate(names):
        for right in names[i+1:]:
            values = []
            for _, day in scores[[left, right]].groupby(level='date'):
                paired = day.dropna()
                if len(paired) >= 2 and paired[left].nunique() > 1 and paired[right].nunique() > 1:
                    values.append(paired[left].rank().corr(paired[right].rank()))
            pairs.append(dict(left=left, right=right, rank_correlation=_metric(np.mean(values) if values else np.nan),
                              eligible_dates=len(values), common_predictions=int(scores[[left,right]].notna().all(axis=1).sum())))
    # Rank on common support: a missing-only security in one member must not
    # manufacture disagreement on identical orderings of jointly covered names.
    complete = scores.dropna().groupby(level='date').rank(pct=True, method='average')
    contributions = complete.mul(pd.Series(weights))
    fused = contributions.sum(axis=1)
    disagreement = complete.std(axis=1, ddof=0) if len(names)>1 else pd.Series(dtype=float)
    per_member = {}
    for name in names:
        stability, concentration = [], []
        previous = None
        for _, day in scores[name].dropna().groupby(level='date'):
            current = day.droplevel('date')
            magnitude = abs(current)
            if magnitude.sum() > 0:
                concentration.append(float(((magnitude/magnitude.sum())**2).sum()))
            if previous is not None:
                paired = pd.concat([previous, current], axis=1).dropna()
                if len(paired)>=2 and all(paired.iloc[:,j].nunique()>1 for j in (0,1)):
                    stability.append(paired.iloc[:,0].rank().corr(paired.iloc[:,1].rank()))
            previous = current
        dates = scores.index.get_level_values('date').nunique()
        finite = scores[name].dropna()
        per_member[name] = dict(available_predictions=int(finite.size),
            score_semantics=receipts[name].provenance.score_semantics,
            score_mean=_metric(finite.mean()), score_std=_metric(finite.std()),
            score_quantiles={str(q): _metric(finite.quantile(q)) for q in (.01, .5, .99)},
            coverage=_metric(scores[name].notna().sum()/(dates*len(assets)) if dates else np.nan),
            rank_stability=_metric(np.mean(stability) if stability else np.nan),
            absolute_score_hhi=_metric(np.mean(concentration) if concentration else np.nan),
            mean_rank_contribution=_metric(contributions[name].mean()), weight=weights[name])
    return dict(status='OK' if len(complete) else 'INSUFFICIENT_DATA', as_of=utc(as_of).isoformat(),
                clock=clock, pairs=pairs, members=per_member,
                rank_disagreement=_metric(disagreement.mean()), common_predictions=len(complete),
                fused_rank_dispersion=_metric(fused.std()),
                contribution_semantics='FIXED_WEIGHT_PERCENTILE_RANK_NOT_RETURN', automatic_actions=False)
