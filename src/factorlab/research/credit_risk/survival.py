"""Explicit time-origin survival and first-event competing-risk estimates."""
from __future__ import annotations

import numpy as np
import pandas as pd


def analyze_survival(data, *, origin_col, entry_col, duration_col, event_col,
                     source_col, event_time_col, censor_time_col, known_at_col, as_of,
                     target_event=1, competing_events=(), covariates=(), duration_unit='days'):
    """Estimate survival; cause-specific Cox coefficients are not default probabilities.

    Entry and duration are elapsed times from each row's explicit origin; duration
    is the observed event/censoring time, not time since delayed entry. Code 0 is
    right censoring. Competing codes denote mutually exclusive first events.
    Source identifies exhaustive first-event ascertainment from entry through
    the event/censoring timestamp. Censor time is the last verified event-free
    follow-up, not merely a database extraction date. Known-at records public
    availability of that evidence. Years use exactly 365.25 elapsed days.
    """
    from statsmodels.duration.survfunc import CumIncidenceRight, SurvfuncRight
    from statsmodels.duration.hazard_regression import PHReg

    if duration_unit not in {'days', 'years'}:
        raise ValueError('duration_unit must be days or years')
    if target_event == 0 or 0 in competing_events or target_event in competing_events:
        raise ValueError('censoring, target and competing codes must be distinct')
    required = [origin_col, entry_col, duration_col, event_col, *covariates]
    if data[required].isna().any().any():
        raise ValueError('complete origin, follow-up, status and covariates required')
    from .cohort import instant

    cutoff = instant(as_of)
    origins = data[origin_col].map(instant)
    entry = data[entry_col].to_numpy(dtype=float)
    time = data[duration_col].to_numpy(dtype=float)
    status = data[event_col].to_numpy()
    if (not np.isfinite(entry).all() or not np.isfinite(time).all()
            or (entry < 0).any() or (time <= entry).any()):
        raise ValueError('require finite 0 <= entry < duration')
    if not set(status) <= {0, target_event, *competing_events}:
        raise ValueError('undeclared event code')
    evidence = np.zeros(len(data), dtype=bool)
    for position, (_, row) in enumerate(data.iterrows()):
        endpoint_col = censor_time_col if row[event_col] == 0 else event_time_col
        names = [source_col, endpoint_col, known_at_col]
        if not all(name in row and pd.notna(row[name]) for name in names):
            continue
        if not str(row[source_col]).strip():
            continue
        endpoint = instant(row[endpoint_col])
        known = instant(row[known_at_col])
        elapsed = (endpoint - origins.iloc[position]).total_seconds() / 86400
        if duration_unit == 'years':
            elapsed /= 365.25
        if not np.isclose(elapsed, time[position], rtol=1e-10, atol=1e-10):
            raise ValueError('duration must match observed event or censor timestamp')
        evidence[position] = endpoint <= known <= cutoff
    excluded = int((~evidence).sum())
    data = data.loc[evidence]
    entry, time, status = entry[evidence], time[evidence], status[evidence]
    meta = dict(as_of=cutoff.isoformat(), evidence_missing_rows=excluded,
                source_col=source_col, event_time_col=event_time_col,
                censor_time_col=censor_time_col, known_at_col=known_at_col,
                origin_col=origin_col, entry_col=entry_col, duration_col=duration_col,
                duration_unit=duration_unit, censor_code=0, target_event=target_event,
                competing_events=list(competing_events), evaluation='DATA_LIMITED',
                evaluation_reason='no installed mature concordance evaluator requested')
    tables = {}
    if not len(data) or not (status == target_event).any():
        meta['reason'] = 'no target events'
        return dict(status='DATA_LIMITED', tables=tables, metadata=meta)
    # All-cause survival is distinct from target incidence in competing-risk data.
    sf = SurvfuncRight(time, status != 0, entry=entry)
    tables['survival'] = pd.DataFrame({'time': sf.surv_times, 'survival': sf.surv_prob})
    limited = excluded > 0
    if competing_events:
        if (entry > 0).any():
            limited = True
            meta['incidence_reason'] = 'statsmodels CIF does not support delayed entry'
        else:
            mapped = np.zeros(len(status), dtype=int)
            for code, event in enumerate((target_event, *competing_events), 1):
                mapped[status == event] = code
            cif = CumIncidenceRight(time, mapped)
            tables['cumulative_incidence'] = pd.DataFrame(
                {'time': cif.times, 'target_cif': cif.cinc[0]})
    else:
        tables['cumulative_incidence'] = pd.DataFrame(
            {'time': sf.surv_times, 'target_cif': 1 - sf.surv_prob})
    if covariates:
        x = data[list(covariates)].to_numpy(dtype=float)
        if not np.isfinite(x).all():
            raise ValueError('finite Cox covariates required')
        fit = PHReg(time, x, status=status == target_event, entry=entry, ties='breslow').fit()
        tables['coefficients'] = pd.DataFrame({'covariate': list(covariates),
                                               'log_hazard_ratio': fit.params,
                                               'standard_error': fit.bse})
        meta['cox_estimand'] = 'cause_specific_hazard_not_PD'
    return dict(status='DATA_LIMITED' if limited else 'OK', tables=tables, metadata=meta)
