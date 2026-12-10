"""Prediction diagnostics retain undefined cross sections and missing scores."""
import hashlib

import numpy as np
import pandas as pd


def differential(actual, reference, names, *, atol=1e-8, rtol=1e-6):
    """Separate finite arithmetic differences from NaN/Inf representation changes."""
    actual, reference = np.asarray(actual), np.asarray(reference)
    if actual.shape != reference.shape or actual.ndim != 2 or actual.shape[1] != len(names):
        raise ValueError("Aligned two-dimensional feature arrays required")
    rows = []
    for i, name in enumerate(names):
        a, b = actual[:, i], reference[:, i]
        finite = np.isfinite(a) & np.isfinite(b)
        delta = np.abs(a[finite] - b[finite])
        rows.append({"name": name, "joint_finite": int(finite.sum()),
                     "finite_mask_mismatch": int((np.isfinite(a) != np.isfinite(b)).sum()),
                     "nan_mask_mismatch": int((np.isnan(a) != np.isnan(b)).sum()),
                     "positive_inf_mismatch": int((np.isposinf(a) != np.isposinf(b)).sum()),
                     "negative_inf_mismatch": int((np.isneginf(a) != np.isneginf(b)).sum()),
                     "outside_tolerance": int((~np.isclose(a[finite], b[finite], atol=atol, rtol=rtol)).sum()),
                     "max_absolute": float(delta.max()) if len(delta) else None,
                     "atol": atol, "rtol": rtol})
    return rows


def ordered_scores(frame, *, tie_seed):
    """Descending score, then seeded security identity independent of row order.

    This provides reproducibility, not absence of security-selection bias.
    Distinct predeclared tie seeds form path sensitivity, not new observations.
    """
    if frame[['date', 'symbol']].duplicated().any():
        raise ValueError('Duplicate security/date score')
    result = frame.loc[np.isfinite(frame.score)].copy()
    result['_tie'] = [hashlib.sha256(f'{tie_seed}:{symbol}'.encode()).hexdigest()
                      for symbol in result.symbol]
    return result.sort_values(['date', 'score', '_tie', 'symbol'],
                              ascending=[True, False, True, True], kind='stable').drop(columns='_tie')


def daily_prediction_metrics(frame, *, minimum_cross_section):
    """Use all submitted securities for coverage; IC uses finite score/label pairs."""
    rows = []
    for date, group in frame.groupby('date', sort=True):
        score_ok = np.isfinite(group.score)
        pairs = group.loc[score_ok & np.isfinite(group.economic_label)]
        available = group.loc[score_ok, 'score']
        n = len(available)
        tied = int(available.duplicated(keep=False).sum())
        valid_ic = (len(pairs) >= minimum_cross_section and
                    pairs.score.nunique() > 1 and pairs.economic_label.nunique() > 1)
        reason = ('INSUFFICIENT_PAIRS' if len(pairs) < minimum_cross_section else
                  'CONSTANT_SCORE' if pairs.score.nunique() < 2 else
                  'CONSTANT_LABEL' if pairs.economic_label.nunique() < 2 else None)
        rows.append(dict(date=date, submitted=len(group), predicted=n,
                         coverage=n / len(group), pairs=len(pairs),
                         unique_scores=available.nunique(), tied_securities=tied,
                         tie_fraction=tied / n if n else None,
                         prediction_variance=float(available.var(ddof=0)) if n else None,
                         mse=float(np.mean((pairs.score - pairs.label) ** 2)) if len(pairs) else None,
                         ic=float(pairs.score.corr(pairs.economic_label)) if valid_ic else None,
                         rank_ic=float(pairs.score.corr(pairs.economic_label, method='spearman')) if valid_ic else None,
                         ic_unavailable_reason=reason))
    return pd.DataFrame(rows)


def compare_predictions(left, right):
    """Pair by identities, keeping model-specific missingness visible."""
    keys = ['date', 'symbol']
    if left.duplicated(keys).any() or right.duplicated(keys).any():
        raise ValueError('Duplicate prediction keys')
    joined = left[keys + ['score']].merge(right[keys + ['score']], on=keys, how='outer',
                                          suffixes=('_left', '_right'), indicator=True,
                                          validate='one_to_one')
    paired = joined.loc[np.isfinite(joined.score_left) & np.isfinite(joined.score_right)].copy()
    delta = paired.score_left - paired.score_right
    ranks = paired.groupby('date')[['score_left', 'score_right']].rank(method='average')
    rank_disagreements = int((ranks.score_left != ranks.score_right).sum())
    return dict(union_rows=len(joined), matched_rows=int(joined._merge.eq('both').sum()),
                finite_pairs=len(paired), missing_left=int((~np.isfinite(joined.score_left)).sum()),
                missing_right=int((~np.isfinite(joined.score_right)).sum()),
                mean_absolute_difference=float(delta.abs().mean()) if len(delta) else None,
                max_absolute_difference=float(delta.abs().max()) if len(delta) else None,
                rank_disagreements=rank_disagreements,
                pearson=float(paired.score_left.corr(paired.score_right))
                if len(paired) > 1 and paired.score_left.nunique() > 1 and paired.score_right.nunique() > 1 else None)
