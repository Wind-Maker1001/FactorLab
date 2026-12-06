"""Historical eligibility, follow-up and financial-vintage regressions."""
import pandas as pd
import pytest

from factorlab.research.credit_risk.cohort import (
    EVENT_COLUMNS, build_cohort, select_financial_facts, temporal_split,
)


def definition(**changes):
    return dict(schema_version=1, target_event='company_default', horizon_days=365,
                cohort_id='controlled', data_version='v1', label_definition='first-default-v1',
                as_of='2024-01-01T00:00:00Z', **changes)


def observation(issuer='a', **changes):
    row = dict(issuer_id=issuer, observation_at='2021-10-01T04:00:00Z',
               eligibility_start='2020-01-01T00:00:00Z', eligibility_end='2023-01-01T00:00:00Z',
               eligibility_known_at='2021-09-01T00:00:00Z', eligibility_source='controlled historical register',
               features_available_at='2021-08-06T04:00:00Z', feature_source='controlled original filing',
               followup_start='2021-10-01T04:00:00Z', followup_end='2022-10-01T04:00:00Z',
               followup_known_at='2022-10-02T00:00:00Z', followup_source='controlled exhaustive event register',
               coverage_event_types='["company_default"]')
    return {**row, **changes}


def event(kind='company_default', **changes):
    return {**dict(issuer_id='a', event_id='e1', event_group_id='g1', event_type=kind,
                   occurred_at='2022-06-15T04:00:00Z', public_at='2022-06-16T20:00:00Z',
                   source='controlled event original'), **changes}


def test_no_event_requires_exhaustive_followup():
    rows = [observation('a'), observation('b', followup_source=None),
            observation('c', followup_end='2022-09-30T00:00:00Z')]
    result = build_cohort(pd.DataFrame(rows), None, definition())
    assert [row['label'] for row in result['rows']] == [0, None, None]
    assert result['counts']['negatives'] == 1
    assert result['qualification'] == 'DATA_LIMITED'


def test_current_membership_and_future_features_not_projected_back():
    rows = [observation('a', eligibility_known_at='2026-01-01T00:00:00Z'),
            observation('b', features_available_at='2021-11-08T05:00:00Z')]
    result = build_cohort(pd.DataFrame(rows), None, definition())
    assert result['counts']['mature_rows'] == 0
    assert result['audit'][0]['reasons'] == ['not_eligible_at_observation']
    assert result['audit'][1]['reasons'] == ['features_not_available_before_observation']


def test_bankruptcy_is_not_company_or_bond_default():
    observations = pd.DataFrame([observation()])
    result = build_cohort(observations, pd.DataFrame([event('bankruptcy')]), definition())
    assert result['rows'][0]['label'] == 0  # Only explicit default coverage establishes this zero.
    observations['followup_source'] = None
    assert build_cohort(observations, pd.DataFrame([event('bankruptcy')]), definition())['rows'][0]['label'] is None
    d = definition()
    d['target_event'] = 'bankruptcy'
    assert build_cohort(observations, pd.DataFrame([event('bankruptcy')]), d)['rows'][0]['label'] == 1


def test_unpublished_positive_and_unmatured_horizon_not_usable():
    d = definition()
    d['as_of'] = '2022-07-01T00:00:00Z'
    result = build_cohort(pd.DataFrame([observation()]), pd.DataFrame([event()]), d)
    assert result['rows'][0]['label_state'] == 'immature'
    assert result['rows'][0]['label'] is None
    assert build_cohort(pd.DataFrame([observation()]), pd.DataFrame([event()]), definition())['rows'][0]['label'] == 1


def test_competing_exit_not_a_binary_negative_and_ties_not_arbitrary():
    d = definition(competing_events=['merger'], event_estimand='first_event')
    obs = pd.DataFrame([observation(coverage_event_types='["company_default", "merger"]')])
    result = build_cohort(obs, pd.DataFrame([event('merger')]), d)
    assert result['rows'][0]['label_state'] == 'competing_event'
    assert result['rows'][0]['label'] is None
    tied = pd.DataFrame([event(), event('merger', event_id='m1')])
    assert 'simultaneous_endpoint_requires_adjudication' in build_cohort(obs, tied, d)['audit'][0]['reasons']


def test_bond_mapping_does_not_transfer_default_to_other_debt():
    d = definition()
    d['target_event'] = 'bond_default'
    obs = pd.DataFrame([observation(instrument_id='bond-a', instrument_mapping_source='original terms',
                                   coverage_event_types='["bond_default"]')])
    events = pd.DataFrame([event('bond_default', instrument_id='bond-b')])
    assert build_cohort(obs, events, d)['rows'][0]['label'] == 0


def test_competing_ascertainment_known_time_delays_positive_maturity():
    obs = pd.DataFrame([observation(coverage_event_types=['company_default', 'merger'],
                                   followup_known_at='2023-06-01T00:00:00Z')])
    d = definition(competing_events=['merger'], event_estimand='first_event')
    result = build_cohort(obs, pd.DataFrame([event()]), d)
    assert result['rows'][0]['label'] == 1
    assert result['rows'][0]['label_mature_at'] == '2023-06-01T00:00:00+00:00'
    train, _, _ = temporal_split(result['rows'], dict(train_end='2023-01-01T00:00:00Z',
        calibration_end='2024-01-01T00:00:00Z', test_end='2025-01-01T00:00:00Z',
        evaluation_as_of='2026-01-01T00:00:00Z'))
    assert train.empty


def test_bond_target_preserves_issuer_competing_events():
    d = definition(competing_events=['merger'], event_estimand='first_event')
    d['target_event'] = 'bond_default'
    obs = pd.DataFrame([observation(instrument_id='bond-a', instrument_mapping_source='terms',
                                   coverage_event_types=['bond_default', 'merger'])])
    events = pd.DataFrame([event('merger')])
    result = build_cohort(obs, events, d)
    assert result['rows'][0]['label_state'] == 'competing_event'
    assert result['rows'][0]['label'] is None


def test_training_labels_cannot_reach_calibration_or_test():
    rows = [dict(issuer_id='a', observation_at='2020-01-01T00:00:00Z', label=1,
                 label_mature_at='2022-01-01T00:00:00Z'),
            dict(issuer_id='b', observation_at='2021-02-01T00:00:00Z', label=0,
                 label_mature_at='2022-02-01T00:00:00Z'),
            dict(issuer_id='c', observation_at='2022-02-01T00:00:00Z', label=1,
                 label_mature_at='2023-02-01T00:00:00Z')]
    train, calibration, test = temporal_split(rows, dict(train_end='2021-01-01T00:00:00Z',
        calibration_end='2022-01-01T00:00:00Z', test_end='2023-01-01T00:00:00Z',
        evaluation_as_of='2024-01-01T00:00:00Z'))
    assert len(train) == len(calibration) == 0
    assert list(test.issuer_id) == ['c']


def test_financial_revision_and_subsidiary_are_separate_contexts():
    common = dict(concept='cash', unit='USD_million', context_id='parent_consolidated',
                  source='SEC original R2', historical_evidence='original_filing_verified')
    facts = pd.DataFrame([
        {**common, 'issuer_id':'0000887921', 'period_end':'2021-06-30',
         'available_at':'2021-08-06T04:00:00Z', 'accession':'0000887921-21-000014', 'value':109.8},
        {**common, 'issuer_id':'0000887921', 'period_end':'2021-09-30',
         'available_at':'2021-11-08T05:00:00Z', 'accession':'0000887921-21-000018', 'value':73.3},
        {**common, 'issuer_id':'0000890547', 'period_end':'2021-06-30',
         'available_at':'2021-08-06T04:00:00Z', 'accession':'0000887921-21-000014', 'value':1172.2}])
    selected = select_financial_facts(facts, pd.DataFrame([dict(issuer_id='0000887921', observation_at='2021-10-01T04:00:00Z')]))
    assert list(selected.value) == [109.8]
    assert list(selected.issuer_id) == ['0000887921']
    facts.loc[0, 'historical_evidence'] = 'current_snapshot'
    assert select_financial_facts(facts, pd.DataFrame([dict(issuer_id='0000887921', observation_at='2021-10-01T04:00:00Z')])).empty


def test_followup_cannot_certify_future_horizon_and_native_lists_are_supported():
    obs = pd.DataFrame([observation(coverage_event_types=['company_default'])])
    assert build_cohort(obs, None, definition())['rows'][0]['label'] == 0
    obs['followup_known_at'] = '2022-01-01T00:00:00Z'
    assert build_cohort(obs, None, definition())['rows'][0]['label'] is None


def test_empty_cohort_preserves_schema_but_missing_headers_are_invalid():
    result = build_cohort(pd.DataFrame(columns=['issuer_id', 'observation_at']), None, definition())
    assert result['qualification'] == 'DATA_LIMITED'
    assert result['rows'] == result['audit'] == []
    assert result['counts']['candidate_rows'] == result['counts']['mature_rows'] == 0
    assert result['counts']['positives'] == result['counts']['negatives'] == 0
    assert result['row_schema']['label'] == 'Int64'
    assert result['row_schema']['issuer_id'] == 'string'
    assert result['row_schema']['observation_at'] == 'datetime64[ns, UTC]'
    with pytest.raises(ValueError, match='identity required'):
        build_cohort(pd.DataFrame(), None, definition())


def test_timezone_and_duplicate_contracts_fail():
    obs = pd.DataFrame([observation(observation_at='2021-10-01')])
    with pytest.raises(ValueError, match='timezone'):
        build_cohort(obs, None, definition())
    with pytest.raises(ValueError, match='unique'):
        build_cohort(pd.DataFrame([observation(), observation()]), None, definition())
