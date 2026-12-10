import sqlite3

import pytest

from factorlab.experiments.tracker import ExperimentTracker
from tests.research.test_experiment_tracker import add, definition


def test_page_filters_before_limit_and_bounds_authoritative_reads(tmp_path, definition, monkeypatch):
    tracker = ExperimentTracker(tmp_path)
    tracker.create_experiment('e1', definition)
    for i in range(12):
        add(tracker, f'r{i:02}', status='FAILED' if i < 8 else 'SUCCEEDED')
    reader = ExperimentTracker(tmp_path, readonly=True)
    reads = []
    original = reader.get_run

    def read(identifier):
        reads.append(identifier)
        return original(identifier)

    monkeypatch.setattr(reader, 'get_run', read)
    page = reader.query_page(status='SUCCEEDED', limit=2)
    assert reads == ['r08', 'r09']
    assert page['next_cursor'] == 'r09'
    page = reader.query_page(status='SUCCEEDED', limit=2, after=page['next_cursor'])
    assert [record['id'] for record in page['records']] == ['r10', 'r11']
    assert page['next_cursor'] is None
    assert reader.query_page(model='missing')['records'] == []
    assert reader.query_page(qualification='UNKNOWN')['records'] == []


def test_large_index_page_does_not_open_unselected_records_or_artifacts(tmp_path, definition, monkeypatch):
    tracker = ExperimentTracker(tmp_path)
    tracker.create_experiment('e1', definition)
    artifact = tmp_path / 'account.jsonl'
    with artifact.open('wb') as stream:
        stream.truncate(1024 ** 3)
    add(tracker, 'a-selected', artifacts={'account': {'path': str(artifact)}})
    with tracker._db() as db:
        db.executemany('INSERT INTO records VALUES (?,?,?,?)',
                       [('runs', f'z{i:06}', 'e1', '{}') for i in range(10000)])
    reader = ExperimentTracker(tmp_path, readonly=True)
    page = reader.query_page(limit=1)
    assert [record['id'] for record in page['records']] == ['a-selected']
    assert page['next_cursor'] == 'a-selected'


def test_readonly_missing_store_does_not_create_it(tmp_path):
    root = tmp_path / 'missing'
    reader = ExperimentTracker(root, readonly=True)
    with pytest.raises(sqlite3.OperationalError):
        reader.query_page()
    assert not root.exists()


def test_readonly_publication_creates_no_record(tmp_path, definition):
    ExperimentTracker(tmp_path)
    reader = ExperimentTracker(tmp_path, readonly=True)
    with pytest.raises(PermissionError):
        reader.create_experiment('e1', definition)
    assert not (tmp_path / 'experiments/e1.json').exists()


def test_comparison_explains_incompatible_fields_and_preserves_failure(tmp_path, definition):
    from copy import deepcopy

    tracker = ExperimentTracker(tmp_path)
    tracker.create_experiment('e1', definition)
    other = deepcopy(definition)
    other['windows']['test'] = ['2022-01-01', '2022-03-01']
    other['walk_forward']['qualification'] = 'DATA_LIMITED'
    tracker.create_experiment('e2', other)
    add(tracker)
    add(tracker, 'r2', 'e2', status='FAILED', portfolio_metrics={'net_return': -0.1})
    report = tracker.comparison_report(['r1', 'r2'])
    assert not report['comparable']
    assert {issue['field'] for issue in report['issues']} >= {
        '/test/0', '/test/1', '/status', '/walk_forward/qualification',
    }
    assert report['rows'][1]['portfolio_metrics']['net_return'] == -0.1
    assert report['rows'][1]['financial_qualification']['qualification'] == 'DATA_LIMITED'
    assert 'ranking' not in report


def test_comparison_prediction_identity_and_financial_unknowns(tmp_path, definition):
    tracker = ExperimentTracker(tmp_path)
    tracker.create_experiment('e1', definition)
    add(tracker)
    add(tracker, 'r2')
    assert tracker.comparison_report(['r1', 'r2'])['comparable']
    definition['costs'] = {'bps': 10}
    tracker.create_experiment('financial', definition)
    for identifier in ('f1', 'f2'):
        add(tracker, identifier, 'financial')
    report = tracker.comparison_report(['f1', 'f2'])
    assert not report['comparable']
    assert {issue['field'] for issue in report['issues']} == {
        '/evaluation/benchmark', '/evaluation/capital_definition'}


@pytest.mark.parametrize('limit', [0, -1, True, 1001, 1.5])
def test_invalid_page_limit(tmp_path, limit):
    with pytest.raises(ValueError, match='limit'):
        ExperimentTracker(tmp_path).query_page(limit=limit)
