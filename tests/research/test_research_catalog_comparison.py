"""Shared comparison eligibility preserves local reports and cross-store references."""
from copy import deepcopy

import pytest

from factorlab.experiments.tracker import (
    SAFETY,
    ExperimentTracker,
    comparison_report_records,
    _comparison_differences,
)


@pytest.fixture
def tracker_entries(tmp_path):
    tracker = ExperimentTracker(tmp_path / 'tracker')
    definition = dict(
        model='ridge', parameters={'alpha': 1}, factors=[],
        dataset={'snapshot': 'pinned'}, label={'name': 'return'},
        windows={'train': None, 'validation': None,
                 'test': ['2024-01-01', '2024-02-01']},
        walk_forward={'mode': 'fixed'}, costs={'commission': 0.001},
    )
    tracker.create_experiment('experiment', definition)
    entries = []
    for identifier in ('first', 'second'):
        record = tracker.append_run(
            'experiment', identifier, code={'commit': None, 'tree': None},
            environment={}, command=[], status='SUCCEEDED',
            qualification='SYNTHETIC', prediction_metrics={'ic': 0.2},
            portfolio_metrics={'return': 0.1},
            validation={'sample_hash': 'sample', 'evaluation': {
                'benchmark': 'benchmark', 'capital_definition': 'fully-funded'}},
        )
        entries.append((identifier, record, deepcopy(definition)))
    return tracker, entries


def test_shared_report_matches_local_and_legacy_compare(tracker_entries):
    tracker, entries = tracker_entries
    identifiers = [entry[0] for entry in entries]
    report = comparison_report_records(entries)
    assert report == tracker.comparison_report(identifiers)
    legacy = tracker.compare(identifiers)
    assert report['binding'] == legacy['binding']
    assert report['safety'] == legacy['safety'] == SAFETY
    assert report['comparable'] is True
    assert report['issues'] == []
    assert [row['run_id'] for row in report['rows']] == identifiers
    for row, legacy_row in zip(report['rows'], legacy['rows']):
        assert {key: row[key] for key in legacy_row} == legacy_row


def test_research_capability_covers_registered_entries():
    from factorlab.experiments.research_tasks import ENTRIES, COMPARISON_CAPABILITIES, comparison_capability
    assert set(COMPARISON_CAPABILITIES) == set(ENTRIES)
    assert sum(comparison_capability(entry) == 'UNSUPPORTED' for entry in ENTRIES) == 24


@pytest.mark.parametrize('entry', ['gbm', 'strategy_package_replay', 'fixed_income'])
def test_unsupported_research_rejects_even_supplied_identities(tracker_entries, entry):
    _, entries = tracker_entries
    for _, record, _ in entries:
        record['payload']['run']['validation']['research_entry'] = entry
    report = comparison_report_records(entries)
    assert not report['comparable']
    assert sum(issue['code'] == 'UNSUPPORTED_RESEARCH_COMPARISON' for issue in report['issues']) == 2


def test_unknown_research_entry_rejected(tracker_entries):
    _, entries = tracker_entries
    entries[0][1]['payload']['run']['validation']['research_entry'] = 'unknown'
    report = comparison_report_records(entries)
    assert not report['comparable']
    assert any(issue['code'] == 'UNKNOWN_RESEARCH_ENTRY' and issue['actual'] == 'unknown'
               for issue in report['issues'])


@pytest.mark.parametrize('entry', ['credit_risk', 'cross_strategy'])
def test_supported_research_requires_real_evaluation_identity(tracker_entries, entry):
    _, entries = tracker_entries
    for _, record, _ in entries:
        validation = record['payload']['run']['validation']
        validation['research_entry'] = entry
        validation['evaluation']['protocol'] = 'CREDIT_PD_TEMPORAL_HOLDOUT'
    assert comparison_report_records(entries)['comparable']
    entries[1][1]['payload']['run']['validation']['sample_hash'] = None
    assert not comparison_report_records(entries)['comparable']
    if entry == 'credit_risk':
        for _, record, _ in entries:
            record['payload']['run']['validation']['sample_hash'] = 'sample'
            record['payload']['run']['validation']['evaluation']['protocol'] = 'survival'
        assert not comparison_report_records(entries)['comparable']


def test_tracker_delegates_records(monkeypatch, tracker_entries):
    tracker, entries = tracker_entries
    captured = []
    expected = object()

    def evaluate(actual):
        captured.extend(actual)
        return expected

    monkeypatch.setattr('factorlab.experiments.tracker.comparison_report_records', evaluate)
    assert tracker.comparison_report(['first', 'second']) is expected
    assert captured == entries


@pytest.mark.parametrize('change, field, code', [
    ('status', '/status', 'RUN_NOT_SUCCEEDED'),
    ('qualification', '/qualification', 'UNKNOWN_COMPARISON_IDENTITY'),
    ('sample_hash', '/sample_hash', 'UNKNOWN_COMPARISON_IDENTITY'),
    ('benchmark', '/evaluation/benchmark', 'UNKNOWN_FINANCIAL_IDENTITY'),
    ('capital_definition', '/evaluation/capital_definition', 'UNKNOWN_FINANCIAL_IDENTITY'),
    ('costs', '/costs/commission', 'INCOMPATIBLE_COMPARISON_IDENTITY'),
])
def test_structured_refs_identify_ineligible_run(tracker_entries, change, field, code):
    _, entries = tracker_entries
    refs = [{'store_id': 'left', 'run_id': 'same'},
            {'store_id': 'right', 'run_id': 'same'}]
    entries = [(ref, record, definition)
               for ref, (_, record, definition) in zip(refs, entries)]
    run = entries[1][1]['payload']['run']
    if change == 'status':
        run['status'] = 'FAILED'
    elif change == 'qualification':
        run['qualification'] = 'UNKNOWN'
    elif change == 'sample_hash':
        run['validation']['sample_hash'] = None
    elif change in ('benchmark', 'capital_definition'):
        run['validation']['evaluation'][change] = None
    else:
        entries[1][2]['costs']['commission'] = 0.002
    report = comparison_report_records(entries)
    assert report['comparable'] is False
    assert 'binding' not in report
    assert [row['run_id'] for row in report['rows']] == refs
    assert any(issue['run_id'] == refs[1] and issue['field'] == field
               and issue['code'] == code for issue in report['issues'])
    assert report['safety'] == SAFETY


def test_cross_store_refs_are_distinct_and_preserve_order(tracker_entries):
    _, entries = tracker_entries
    refs = [{'store_id': 'z', 'run_id': 'same'},
            {'store_id': 'a', 'run_id': 'same'}]
    report = comparison_report_records([
        (ref, record, definition)
        for ref, (_, record, definition) in zip(refs, entries)
    ])
    assert report['comparable'] is True
    assert report['issues'] == []
    assert [row['run_id'] for row in report['rows']] == refs


def test_duplicate_refs_use_canonical_json(tracker_entries):
    _, entries = tracker_entries
    refs = [{'store_id': 'store', 'run_id': 'run'},
            {'run_id': 'run', 'store_id': 'store'}]
    with pytest.raises(ValueError, match='distinct runs'):
        comparison_report_records([
            (ref, record, definition)
            for ref, (_, record, definition) in zip(refs, entries)
        ])


@pytest.mark.parametrize('count', [0, 1, 101])
def test_shared_report_requires_bounded_selection(tracker_entries, count):
    _, entries = tracker_entries
    with pytest.raises(ValueError, match='between 2 and 100'):
        comparison_report_records([entries[0]] * count)


def test_prediction_only_does_not_require_financial_identities(tracker_entries):
    _, entries = tracker_entries
    for _, record, definition in entries:
        definition['costs'] = {'mode': 'NOT_APPLICABLE_PREDICTION'}
        record['payload']['run']['validation']['evaluation'] = {'mode': 'prediction'}
    assert comparison_report_records(entries)['comparable'] is True


def test_empty_sample_retains_legacy_error(tracker_entries):
    _, entries = tracker_entries
    for _, record, _ in entries:
        record['payload']['run']['validation']['sample_hash'] = ''
    with pytest.raises(ValueError, match='Sample and evaluation identities required'):
        comparison_report_records(entries)


@pytest.mark.parametrize('expected, actual', [(True, 1), (False, 0), (True, 1.0), (1, 1.0)])
def test_comparison_identity_preserves_json_leaf_types(expected, actual):
    issues = _comparison_differences({'nested': [expected]}, {'nested': [actual]}, 'run')
    assert issues == [dict(run_id='run', field='/nested/0',
                           code='INCOMPATIBLE_COMPARISON_IDENTITY',
                           expected=expected, actual=actual)]


@pytest.mark.parametrize('expected, actual, expected_present, actual_present', [
    ({}, {'key': None}, False, True),
    ({'key': None}, {}, True, False),
])
def test_comparison_identity_distinguishes_missing_from_null(
        expected, actual, expected_present, actual_present):
    issues = _comparison_differences([expected], [actual], 'run')
    assert issues == [dict(run_id='run', field='/0/key',
                           code='INCOMPATIBLE_COMPARISON_IDENTITY',
                           expected=None, actual=None,
                           expected_present=expected_present, actual_present=actual_present)]


def test_comparison_identity_identical_nested_json():
    expected = {'nested': [True, 1, 1.0, None, {'a/b~': None}], 'other': {}}
    actual = {'other': {}, 'nested': [True, 1, 1.0, None, {'a/b~': None}]}
    assert _comparison_differences(expected, actual, 'run') == []


def test_comparison_identity_different_list_lengths():
    assert _comparison_differences([True], [True, None], 'run') == [dict(
        run_id='run', field='', code='INCOMPATIBLE_COMPARISON_IDENTITY',
        expected=[True], actual=[True, None])]
