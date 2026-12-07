"""Explicit report and maintenance evidence adapters."""
from hashlib import sha256
import json
import sqlite3

import pytest

from factorlab.experiments.research_catalog_sources import source_records


def test_report_preserves_negative_qualifications_and_identity(tmp_path):
    path = tmp_path / 'negative.json'
    report = {'status': 'FAILED', 'hypothesis': 'no improvement',
              'qualification': {'financial': False}, 'reason': 'insufficient evidence'}
    content = json.dumps(report).encode()
    path.write_bytes(content)
    page = source_records('report', path)
    record, = page['records']
    assert record['summary']['report'] == report
    assert record['evidence']['sha256'] == sha256(content).hexdigest()
    assert record['record_kind'] == 'report'
    assert 'run_id' not in record
    assert page['next_cursor'] is None
    path.write_text(json.dumps(dict(report, status='REJECTED')))
    updated, = source_records('report', path)['records']
    assert updated['record_id'] == record['record_id']
    assert updated['fingerprint'] != record['fingerprint']


def test_markdown_is_not_reclassified(tmp_path):
    path = tmp_path / 'report.md'
    text = '# Failed hypothesis\nQualification: not financially validated.\n'
    path.write_bytes(text.encode('utf-8'))
    record, = source_records('report', path)['records']
    assert record['summary'] == {'text': text}
    with pytest.raises(ValueError, match='exceeds max_bytes'):
        source_records('report', path, max_bytes=10)


@pytest.fixture
def database(tmp_path):
    path = tmp_path / 'maintenance.sqlite'
    with sqlite3.connect(path) as db:
        db.executescript('''
          CREATE TABLE occurrences(id TEXT PRIMARY KEY, contract TEXT, period TEXT, context TEXT);
          CREATE TABLE nodes(occurrence TEXT, name TEXT, job TEXT, state TEXT, reason TEXT,
                             receipt TEXT, PRIMARY KEY(occurrence,name));
          CREATE TABLE jobs(id TEXT PRIMARY KEY, handler TEXT, version TEXT, work TEXT,
                            state TEXT, attempts INTEGER, next_at REAL, reason TEXT, receipt TEXT);
        ''')
        db.execute('INSERT INTO occurrences VALUES(?,?,?,?)',
                   ('o1', 'contract', '2026-12-04', json.dumps({'clock': 'ACTUAL'})))
        db.executemany('INSERT INTO nodes VALUES(?,?,?,?,?,?)', [
            ('o1', 'evaluate', None, 'WAITING', 'labels_not_mature', None),
            ('o1', 'misleading_immature_name', 'j1', 'BLOCKED', 'FAILED_GATE', None),
            ('o1', 'waiting_without_reason', None, 'WAITING', None, None),
        ])
        db.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?,?)',
                   ('j1', 'actual_handler', '1', '{}', 'BLOCKED', 1, 0, 'FAILED_GATE',
                    json.dumps({'publication_path': 'never-open/publication.json',
                                'status': 'rejected', 'qualification': False})))
    return path


def test_maintenance_keyset_pages_preserve_native_evidence(database):
    before = database.read_bytes()
    pages = []
    cursor = None
    while True:
        page = source_records('maintenance', database, after=cursor, limit=1)
        pages.extend(page['records'])
        cursor = page['next_cursor']
        if cursor is None:
            break
    assert len(pages) == 5
    assert len({r['record_id'] for r in pages}) == 5
    evaluate = next(r for r in pages if r['summary'].get('name') == 'evaluate')
    assert evaluate['summary']['state'] == 'WAITING'
    assert evaluate['summary']['reason'] == 'labels_not_mature'
    assert evaluate['evidence']['native_ids'] == {'occurrence': 'o1', 'name': 'evaluate'}
    assert evaluate['fingerprint'] == evaluate['evidence']['row_sha256']
    job = next(r for r in pages if r['record_kind'] == 'maintenance_job')
    assert job['summary']['receipt']['qualification'] is False
    assert job['summary']['receipt']['status'] == 'rejected'
    assert database.read_bytes() == before
    assert source_records('maintenance', database)['records'] == pages


def test_bounded_rows_and_cursor_source(database, tmp_path):
    with sqlite3.connect(database) as db:
        db.execute('UPDATE occurrences SET context=?', (json.dumps({'reason': 'x' * 2000}),))
    with pytest.raises(ValueError, match='row exceeds'):
        source_records('maintenance', database, max_bytes=1000)
    cursor = source_records('maintenance', database, limit=1)['next_cursor']
    other = tmp_path / 'other'
    other.mkdir()
    other_db = other / 'maintenance.sqlite'
    other_db.write_bytes(database.read_bytes())
    with pytest.raises(ValueError, match='cursor'):
        source_records('maintenance', other_db, after=cursor)


def test_missing_database_is_not_created(tmp_path):
    path = tmp_path / 'maintenance.sqlite'
    with pytest.raises(FileNotFoundError):
        source_records('maintenance', path)
    assert not path.exists()
