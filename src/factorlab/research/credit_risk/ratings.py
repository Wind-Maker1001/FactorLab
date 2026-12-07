"""Fixed-horizon paired rating transitions with explicit missing endpoints."""
from __future__ import annotations

import numpy as np
import pandas as pd


def analyze_ratings(data, *, issuer_col, start_col, end_col, start_rating_col,
                    end_rating_col, scale, default_rating, horizon_days,
                    start_known_at_col, end_known_at_col, source_col,
                    coverage_start_col, coverage_end_col, coverage_known_at_col,
                    as_of, unknown_policy='exclude'):
    """One unique issuer/start pair per row; scale is ordered best to worst.

    Unknown endpoints (including withdrawal/exit outside the supplied scale) are
    excluded from transition denominators and reported separately, never mapped
    to survival or default. Missing start ratings cannot define a rating cohort.
    Start/end are effective rating observation times, not publication times.
    Start evidence must be known by start; endpoint and exhaustive rating/exit
    coverage evidence must be known by as_of. Coverage spans the full horizon.
    Source identifies both endpoint ratings and the coverage evidence.
    """
    scale = list(scale)
    if not scale or len(set(scale)) != len(scale) or default_rating not in scale:
        raise ValueError('unique explicit rating scale containing default required')
    if unknown_policy != 'exclude':
        raise ValueError('unknown_policy must be exclude')
    if not isinstance(horizon_days, int) or horizon_days <= 0:
        raise ValueError('positive integer horizon_days required')
    if data[[issuer_col, start_col, end_col]].isna().any().any() or data.duplicated([issuer_col, start_col]).any():
        raise ValueError('unique complete issuer/start pair required')
    from .cohort import instant

    cutoff = instant(as_of)
    start = data[start_col].map(instant)
    end = data[end_col].map(instant)
    evidence = pd.Series(False, index=data.index)
    evidence_cols = [start_known_at_col, end_known_at_col, source_col,
                     coverage_start_col, coverage_end_col, coverage_known_at_col]
    if set(evidence_cols) <= set(data):
        present = data[evidence_cols].notna().all(axis=1) & data[source_col].astype(str).str.strip().ne('')
        rows = data.loc[present]
        sk = rows[start_known_at_col].map(instant)
        ek = rows[end_known_at_col].map(instant)
        cs = rows[coverage_start_col].map(instant)
        ce = rows[coverage_end_col].map(instant)
        ck = rows[coverage_known_at_col].map(instant)
        evidence.loc[present] = ((sk <= start[present]) & (ek <= cutoff)
                                 & (cs <= start[present]) & (ce >= end[present])
                                 & (ck >= end[present]) & (ck <= cutoff)
                                 & (end[present] <= cutoff))
    if not ((end - start) == pd.Timedelta(days=horizon_days)).all():
        raise ValueError('all pairs must span the exact fixed horizon')
    initial = data[start_rating_col]
    final = data[end_rating_col]
    valid_start = initial.isin(scale)
    valid_end = final.isin(scale)
    if ((initial == default_rating) & valid_end & (final != default_rating)).any():
        raise ValueError('default is an absorbing state')
    included = valid_start & valid_end & evidence
    counts = pd.crosstab(initial[included], final[included]).reindex(index=scale, columns=scale, fill_value=0)
    denominators = counts.sum(axis=1)
    transitions = counts.div(denominators.replace(0, np.nan), axis=0)
    coverage = pd.DataFrame([dict(start_rating=rating,
                                  candidate_pairs=int((initial == rating).sum()),
                                  complete_pairs=int(((initial == rating) & included).sum()),
                                  evidence_missing_pairs=int(((initial == rating) & ~evidence).sum()),
                                  unknown_or_exit_pairs=int(((initial == rating) & ~valid_end).sum()))
                             for rating in scale])
    return dict(status='OK' if len(data) and included.all() else 'DATA_LIMITED',
                tables=dict(transitions=transitions, counts=counts, coverage=coverage),
                metadata=dict(scale=scale, default_rating=default_rating, horizon_days=horizon_days,
                              as_of=cutoff.isoformat(), evidence_missing_pairs=int((~evidence).sum()),
                              unknown_policy=unknown_policy, denominator='complete fixed-horizon pairs by starting rating',
                              unknown_start_pairs=int((~valid_start).sum()),
                              excluded_pairs=int((~included).sum())))
