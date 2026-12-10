"""Source-scoped observations never certify business or financial semantics."""
from factorlab.diagnostics.admission_evidence import key_status, table_observation


def observation(source, *, partial=False):
    return table_observation(
        dict(source=source, logical_table='daily', partitions=3),
        dict(read_partitions=2 if partial else 3, readable_scanned_rows=11,
             inherited_selected_rows=7, physical_data_rows='' if partial else 11),
        dict(conflicting_keys='0', candidate_key_variants='[["code", "date"]]'))


def test_source_isolated_denominator_and_actual_reads():
    rows = [observation('left'), observation('right', partial=True)]
    assert len({(r['source'], r['logical_table']) for r in rows}) == 2
    assert sum(r['partitions_discovered'] for r in rows) == 6
    assert sum(r['partitions_content_scanned'] for r in rows) == 5
    assert sum(r['partitions_inherited_limited'] for r in rows) == 1
    assert {r['source']: r['actual_scanned_rows'] for r in rows} == {'left': 11, 'right': 11}
    assert all(r['inherited_evidence_rows'] == 7 for r in rows)


def test_partial_history_stays_unknown():
    row = observation('partial', partial=True)
    assert row['content_status'] == 'PARTIAL_CONTENT_SCANNED'
    assert row['total_physical_rows'] == row['unscanned_rows'] == ''
    assert row['key_status'] == 'NOT_ASSESSED'
    assert row['research_admission'] != 'READY_SCOPED'
    assert 'HISTORICAL_ALL_FIELD_COVERAGE_UNKNOWN' in row['blockers']


def test_candidate_conflict_is_not_business_certification():
    row = dict(conflicting_keys='1', candidate_key_variants='[["code", "date"]]')
    assert key_status(row) == 'KEY_CONFLICT_OBSERVED'
    row['conflicting_keys'] = '0'
    assert key_status(row) == 'CANDIDATE_KEY_EXACT'
    assert key_status(row, partial=True) == 'NOT_ASSESSED'
    complete = observation('complete')
    assert complete['key_status'] == 'CANDIDATE_KEY_EXACT'
    assert complete['business_key_contract'] == 'NOT_CONFIRMED'
    assert complete['semantic_status'] == 'NOT_ASSESSED'
    assert complete['pit_status'] == 'PIT_UNVERIFIED'
    assert complete['hfq_status'] == 'HFQ_UNVERIFIED'
    assert complete['research_admission'] != 'READY_SCOPED'


def test_columnar_actual_reads_do_not_inherit_rows():
    row = table_observation(dict(source='columnar', logical_table='daily', partitions=2),
        dict(full_content_partitions=2, rows=19), dict(status='KEY_CHECK_BLOCKED_RESOURCE'), columnar=True)
    assert row['actual_scanned_rows'] == row['total_physical_rows'] == 19
    assert row['inherited_evidence_rows'] == ''
    assert row['key_status'] == 'KEY_CHECK_BLOCKED_RESOURCE'
    assert 'BUSINESS_KEY_NOT_CERTIFIED' in row['blockers']
