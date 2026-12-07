"""Bounded, read-only adapters for explicitly selected research evidence."""
from __future__ import annotations

import base64
from hashlib import sha256
import json
from pathlib import Path
import sqlite3


_TABLES = ('occurrences', 'nodes', 'jobs')
_KEYS = {'occurrences': ('id',), 'nodes': ('occurrence', 'name'), 'jobs': ('id',)}
_COLUMNS = {
    'occurrences': ('id', 'contract', 'period', 'context'),
    'nodes': ('occurrence', 'name', 'job', 'state', 'reason', 'receipt'),
    'jobs': ('id', 'handler', 'version', 'work', 'state', 'attempts', 'next_at', 'reason', 'receipt'),
}


def _bytes(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False,
                      allow_nan=False).encode('utf-8')


def _record(kind, native, summary, evidence, digest, max_bytes):
    result = dict(record_id=kind + ':' + sha256(_bytes(native)).hexdigest(),
                  record_kind=kind, summary=summary, evidence=evidence, fingerprint=digest)
    if len(_bytes(result)) > max_bytes:
        raise ValueError('Source record exceeds max_bytes')
    return result


def _cursor(locator, table, key):
    return base64.urlsafe_b64encode(_bytes([locator, table, key])).decode('ascii')


def source_records(kind, path, *, max_bytes=262144, after=None, limit=1000):
    """Return ``{records, next_cursor}`` for an explicit report or maintenance DB.

    ``max_bytes`` bounds each serialized record and each source row/file read.
    Oversized evidence is rejected rather than silently dropping qualifications.
    Maintenance cursors keyset-page occurrences, nodes, then jobs; they are scoped
    to the resolved database locator. No referenced publication files are opened.
    """
    if kind not in {'report', 'maintenance'}:
        raise ValueError('Unknown research source kind')
    if not isinstance(max_bytes, int) or isinstance(max_bytes, bool) or max_bytes <= 0:
        raise ValueError('max_bytes must be positive')
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 1000:
        raise ValueError('limit must be between 1 and 1000')
    source = Path(path).resolve(strict=True)
    locator = str(source)
    if kind == 'report':
        if after is not None:
            raise ValueError('Reports do not have continuation cursors')
        if source.suffix.lower() not in {'.json', '.md', '.markdown'}:
            raise ValueError('Report must be an explicit JSON or markdown file')
        with source.open('rb') as stream:
            content = stream.read(max_bytes + 1)
        if len(content) > max_bytes:
            raise ValueError('Report exceeds max_bytes')
        digest = sha256(content).hexdigest()
        text = content.decode('utf-8-sig')
        # Preserve the recorded assertions, including negative results, verbatim.
        summary = ({'report': json.loads(text)} if source.suffix.lower() == '.json'
                   else {'text': text})
        record = _record('report', locator, summary,
                         {'source_path': locator, 'sha256': digest}, digest, max_bytes)
        return {'records': [record], 'next_cursor': None}
    if source.name != 'maintenance.sqlite':
        raise ValueError('Maintenance source must be an existing maintenance.sqlite')
    table_index, last_key = 0, None
    if after is not None:
        cursor_locator, table_index, last_key = json.loads(base64.urlsafe_b64decode(after))
        if (cursor_locator != locator or type(table_index) is not int
                or table_index not in range(len(_TABLES))
                or not isinstance(last_key, list)
                or len(last_key) != len(_KEYS[_TABLES[table_index]])
                or not all(isinstance(item, str) for item in last_key)):
            raise ValueError('Invalid maintenance cursor')
    records = []
    db = sqlite3.connect(source.as_uri() + '?mode=ro', uri=True)
    db.row_factory = sqlite3.Row
    try:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        for index in range(table_index, len(_TABLES)):
            table = _TABLES[index]
            keys = _KEYS[table]
            columns = _COLUMNS[table]
            key_sql = ','.join(keys)
            where = ''
            parameters = []
            if index == table_index and last_key is not None:
                where = ' WHERE (' + key_sql + ') > (' + ','.join('?' for _ in keys) + ')'
                parameters.extend(last_key)
            # Fetch only native keys and byte lengths before loading bounded rows.
            size_sql = '+'.join('coalesce(length(cast(' + col + ' as blob)),0)' for col in columns)
            rows = db.execute('SELECT ' + key_sql + ',(' + size_sql + ') AS source_bytes FROM '
                              + table + where + ' ORDER BY ' + key_sql + ' LIMIT ?',
                              (*parameters, limit - len(records) + 1))
            for item in rows:
                if len(records) == limit:
                    return {'records': records, 'next_cursor': continuation}
                if item['source_bytes'] > max_bytes:
                    raise ValueError('Maintenance row exceeds max_bytes')
                native = {key: item[key] for key in keys}
                row = dict(db.execute('SELECT ' + ','.join(columns) + ' FROM ' + table
                                      + ' WHERE ' + ' AND '.join(key + '=?' for key in keys),
                                      tuple(native.values())).fetchone())
                digest = sha256(_bytes(row)).hexdigest()
                summary = dict(row)
                for field in ('context', 'receipt', 'work'):
                    if field in summary and summary[field] is not None:
                        summary[field] = json.loads(summary[field])
                evidence = {'source_database': locator, 'table': table,
                            'native_ids': native, 'row_sha256': digest}
                if table == 'nodes':
                    evidence['job_id'] = row['job']
                records.append(_record('maintenance_' + table.rstrip('s'),
                                       [locator, table, native], summary, evidence,
                                       digest, max_bytes))
                continuation = _cursor(locator, index, list(native.values()))
        return {'records': records, 'next_cursor': None}
    finally:
        db.close()
