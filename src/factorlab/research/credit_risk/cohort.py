"""Point-in-time issuer eligibility, endpoint evidence and mature temporal cohorts."""
from __future__ import annotations

import json

import pandas as pd

EVENT_TYPES = frozenset({'company_default', 'bond_default', 'bankruptcy', 'financial_distress',
                         'delisting', 'suspension', 'merger', 'privatization', 'other_exit'})
TARGETS = frozenset({'company_default', 'bond_default', 'bankruptcy', 'financial_distress'})
OBSERVATION_KEYS = ['issuer_id', 'observation_at']
EVENT_COLUMNS = ['issuer_id', 'event_id', 'event_group_id', 'event_type', 'occurred_at',
                 'public_at', 'source']


def instant(value):
    """Require an explicit timezone; dates alone do not establish intraday availability."""
    result = pd.Timestamp(value)
    if pd.isna(result) or result.tzinfo is None:
        raise ValueError('credit timestamps require explicit timezone')
    return result.tz_convert('UTC')


def _present(value):
    if isinstance(value, (list, tuple)):
        return True
    return value is not None and not (isinstance(value, str) and not value.strip()) and not bool(pd.isna(value))


def _has(row, *names):
    return all(name in row and _present(row[name]) for name in names)


def _event_types(value):
    values = json.loads(value) if isinstance(value, str) else value
    if not isinstance(values, (list, tuple)) or set(values) - EVENT_TYPES:
        raise ValueError('coverage_event_types must declare recognized endpoint coverage')
    return set(values)


def validate_definition(definition):
    if definition['schema_version'] != 1 or definition['target_event'] not in TARGETS:
        raise ValueError('versioned credit endpoint required')
    if type(definition['horizon_days']) is not int or definition['horizon_days'] <= 0:
        raise ValueError('positive integer prediction horizon required')
    for name in ('cohort_id', 'data_version', 'label_definition'):
        if not isinstance(definition[name], str) or not definition[name].strip():
            raise ValueError(name + ' identity required')
    instant(definition['as_of'])
    competitors = definition.get('competing_events', [])
    if not isinstance(competitors, list) or set(competitors) - EVENT_TYPES or definition['target_event'] in competitors:
        raise ValueError('declare separate competing endpoints')
    # Bankruptcy and default can follow one another. This endpoint is explicitly first-event.
    if competitors and definition.get('event_estimand') != 'first_event':
        raise ValueError('competing endpoints require explicit first_event estimand')


def build_cohort(observations, events, definition):
    """Derive labels; absent event rows alone never establish a negative.

    Coverage is an independently evidenced, exhaustive endpoint ascertainment interval,
    not the latest filing date. All intervals are [start, end); label maturity is
    conservatively no earlier than the full prediction horizon and public evidence.
    """
    validate_definition(definition)
    target = definition['target_event']
    horizon = pd.Timedelta(days=definition['horizon_days'])
    as_of = instant(definition['as_of'])
    competitors = set(definition.get('competing_events', []))
    needed = {target} | competitors
    required = {'issuer_id', 'observation_at'}
    if not required <= set(observations):
        raise ValueError('stable issuer and observation identity required')
    data = observations.copy()
    data['observation_at'] = data.observation_at.map(instant)
    keys = OBSERVATION_KEYS + (['instrument_id'] if target == 'bond_default' else [])
    if not set(keys) <= set(data) or data.duplicated(keys).any() or data.issuer_id.isna().any():
        raise ValueError('unique issuer/observation/instrument identity required')
    if events is None:
        events = pd.DataFrame(columns=EVENT_COLUMNS)
    if not set(EVENT_COLUMNS) <= set(events):
        raise ValueError('event identity, kind, occurrence, public time and source required')
    events = events.copy()
    if len(events):
        if set(events.event_type) - EVENT_TYPES or events[EVENT_COLUMNS].isna().any().any():
            raise ValueError('event evidence must be complete and typed')
        if events.duplicated(['issuer_id', 'event_id']).any():
            raise ValueError('duplicate issuer event identity')
        for name in ('occurred_at', 'public_at'):
            events[name] = events[name].map(instant)
        if (events.source.astype(str).str.strip() == '').any():
            raise ValueError('event source required')
    groups = {str(key): value for key, value in events.groupby('issuer_id', sort=False)}
    rows, audit = [], []
    for _, row in data.iterrows():
        anchor = row.observation_at
        end = anchor + horizon
        result = row.to_dict()
        result.update(horizon_end=end.isoformat(), label=None, label_mature_at=None,
                      label_state='unknown', event_group_id=None, event_id=None,
                      target_event=target, duration_days=None, event_code=None)
        reasons = []
        if not _has(row, 'eligibility_start', 'eligibility_end', 'eligibility_known_at', 'eligibility_source'):
            reasons.append('historical_eligibility_evidence_missing')
        elif not (instant(row.eligibility_start) <= anchor < instant(row.eligibility_end)
                  and instant(row.eligibility_known_at) < anchor):
            reasons.append('not_eligible_at_observation')
        if target == 'bond_default' and not _has(row, 'instrument_id', 'instrument_mapping_source'):
            reasons.append('bond_issuer_mapping_missing')
        if _has(row, 'features_available_at') and instant(row.features_available_at) >= anchor:
            reasons.append('features_not_available_before_observation')
        if not _has(row, 'feature_source', 'features_available_at'):
            reasons.append('feature_availability_evidence_missing')
        issuer_events = groups.get(str(row.issuer_id), events.iloc[:0])
        if target == 'bond_default' and len(issuer_events):
            bond_events = issuer_events.event_type == 'bond_default'
            if bond_events.any() and ('instrument_id' not in issuer_events
                                      or issuer_events.loc[bond_events, 'instrument_id'].isna().any()):
                raise ValueError('bond events require instrument identity')
            if 'instrument_id' in issuer_events:
                issuer_events = issuer_events.loc[~bond_events | (issuer_events.instrument_id == row.instrument_id)]
        relevant = issuer_events.loc[issuer_events.event_type.isin(needed)]
        # A first-event incidence cohort cannot contain prevalent target/competing cases.
        if (relevant.occurred_at < anchor).any():
            reasons.append('prevalent_endpoint')
        future = relevant.loc[(relevant.occurred_at >= anchor) & (relevant.occurred_at < end)]
        covered = False
        coverage_known = None
        if _has(row, 'followup_start', 'followup_end', 'followup_known_at', 'followup_source', 'coverage_event_types'):
            coverage_known = instant(row.followup_known_at)
            covered = (instant(row.followup_start) <= anchor and instant(row.followup_end) >= end
                       and needed <= _event_types(row.coverage_event_types)
                       and end <= coverage_known <= as_of)
        if reasons:
            result['label_state'] = 'ineligible' if 'not_eligible_at_observation' in reasons or 'prevalent_endpoint' in reasons else 'unknown'
        elif len(future):
            first_time = future.occurred_at.min()
            first = future.loc[future.occurred_at == first_time]
            if first.event_type.nunique() > 1:
                reasons.append('simultaneous_endpoint_requires_adjudication')
            elif first.event_type.iloc[0] != target:
                result.update(label_state='competing_event', event_code=2,
                              duration_days=(first_time-anchor).total_seconds()/86400,
                              event_id=first.event_id.iloc[0], event_group_id=first.event_group_id.iloc[0])
                reasons.append('competing_event_not_binary_negative')
            else:
                public = first.public_at.max()
                maturity = max(end, public, coverage_known) if competitors and covered else max(end, public)
                result.update(event_id=first.event_id.iloc[0], event_group_id=first.event_group_id.iloc[0],
                              label_mature_at=maturity.isoformat(), event_code=1,
                              duration_days=(first_time-anchor).total_seconds()/86400)
                # Exhaustive follow-up is needed to rule out an earlier competing endpoint.
                if competitors and not covered:
                    reasons.append('competing_endpoint_ascertainment_incomplete')
                elif maturity > as_of:
                    result['label_state'] = 'immature'
                    reasons.append('label_not_mature')
                else:
                    result.update(label=1, label_state='positive')
        elif covered:
            maturity = max(end, coverage_known)
            result.update(label_mature_at=maturity.isoformat(), duration_days=float(definition['horizon_days']), event_code=0)
            if maturity <= as_of:
                result.update(label=0, label_state='negative')
            else:
                result['label_state'] = 'immature'
                reasons.append('label_not_mature')
        else:
            result['label_state'] = 'right_censored' if _has(row, 'followup_end', 'followup_source') else 'unknown'
            reasons.append('complete_endpoint_followup_not_established')
        result['exclusion_reasons'] = reasons
        rows.append(result)
        audit.append(dict(issuer_id=str(row.issuer_id), observation_at=anchor.isoformat(),
                          label_state=result['label_state'], reasons=reasons))
    frame = pd.DataFrame(rows, columns=list(dict.fromkeys([*data.columns,
        'horizon_end', 'label', 'label_mature_at', 'label_state', 'event_group_id',
        'event_id', 'target_event', 'duration_days', 'event_code', 'exclusion_reasons'])))
    frame['label'] = frame.label.astype('Int64')
    frame['observation_at'] = pd.to_datetime(frame.observation_at, utc=True)
    for field in ('issuer_id', 'event_group_id', 'event_id', 'label_state'):
        frame[field] = frame[field].astype('string')
    states = frame.label_state.value_counts().to_dict() if len(frame) else {}
    mature = frame.loc[frame.label.notna()] if len(frame) else frame
    counts = dict(candidate_rows=len(data), candidate_issuers=int(data.issuer_id.nunique()),
                  mature_rows=len(mature), mature_issuers=int(mature.issuer_id.nunique()),
                  positives=int((mature.label == 1).sum()) if len(mature) else 0,
                  negatives=int((mature.label == 0).sum()) if len(mature) else 0,
                  states={str(k): int(v) for k, v in states.items()})
    sufficient = counts['positives'] > 0 and counts['negatives'] > 0 and len(mature) == len(data)
    qualification = 'QUALIFIED' if sufficient else 'DATA_LIMITED'
    if sufficient and definition.get('qualification') == 'CONTROLLED':
        qualification = 'CONTROLLED'
    return dict(qualification=qualification, rows=rows,
                row_schema={name: str(dtype) for name, dtype in frame.dtypes.items()},
                audit=audit, counts=counts,
                target_event=target, horizon_days=definition['horizon_days'],
                label_definition=definition['label_definition'])


def temporal_split(rows, split):
    """Purge horizon/maturity overlap before independent calibration and test."""
    data = (pd.DataFrame(rows).copy() if len(rows) else pd.DataFrame({
        'issuer_id': pd.Series(dtype='string'), 'event_group_id': pd.Series(dtype='string'),
        'label': pd.Series(dtype='Int64'),
        'label_mature_at': pd.Series(dtype='datetime64[ns, UTC]'),
        'observation_at': pd.Series(dtype='datetime64[ns, UTC]')}))
    if not {'label', 'label_mature_at', 'observation_at'} <= set(data):
        raise ValueError('derived credit labels required')
    boundaries = {key: instant(split[key]) for key in ('train_end', 'calibration_end', 'test_end', 'evaluation_as_of')}
    a, b, c, evaluated = [boundaries[k] for k in ('train_end', 'calibration_end', 'test_end', 'evaluation_as_of')]
    if not a < b < c <= evaluated:
        raise ValueError('strictly increasing training/calibration/test boundaries required')
    data['observation_at'] = data.observation_at.map(instant)
    data = data.loc[data.label.notna()].copy()
    data['label_mature_at'] = data.label_mature_at.map(instant)
    train = data.loc[(data.observation_at < a) & (data.label_mature_at < a)]
    calibration = data.loc[(data.observation_at >= a) & (data.observation_at < b) & (data.label_mature_at < b)]
    test = data.loc[(data.observation_at >= b) & (data.observation_at < c) & (data.label_mature_at <= evaluated)]
    return train.copy(), calibration.copy(), test.copy()


def select_financial_facts(facts, observations):
    """Select original-version numeric facts by issuer, context and actual availability.

    Input is an evidenced projection, not a current companyfacts snapshot. The
    SEC adapter's original-filing verification remains authoritative upstream.
    """
    required = {'issuer_id', 'concept', 'period_end', 'available_at', 'accession', 'value',
                'unit', 'context_id', 'source', 'historical_evidence'}
    if not required <= set(facts):
        raise ValueError('original financial context, version and availability evidence required')
    data = facts.copy()
    data['available_at'] = data.available_at.map(instant)
    data['period_end'] = pd.to_datetime(data.period_end, utc=True)
    key = ['issuer_id', 'concept', 'unit', 'context_id', 'period_end', 'accession']
    if data.duplicated(key).any():
        raise ValueError('conflicting financial fact identity')
    result = []
    for _, obs in observations.iterrows():
        anchor = instant(obs.observation_at)
        subset = data.loc[(data.issuer_id == obs.issuer_id) & (data.available_at < anchor)
                          & (data.period_end < anchor) & (data.historical_evidence == 'original_filing_verified')
                          & data.source.notna() & data.accession.notna()]
        # Units and contexts remain separate. Consumers must explicitly pick their intended context.
        selected = subset.sort_values(['period_end', 'available_at', 'accession']).groupby(
            ['concept', 'unit', 'context_id'], sort=False).tail(1)
        for fact in selected.to_dict(orient='records'):
            fact['observation_at'] = anchor.isoformat()
            result.append(fact)
    return pd.DataFrame(result, columns=[*facts.columns, 'observation_at'])
