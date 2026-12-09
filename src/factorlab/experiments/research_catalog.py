"""Explicit research-source registry and rebuildable, bounded metadata catalog."""
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import base64
import json
import os
from pathlib import Path
import sqlite3
import uuid

from .tracker import ExperimentTracker, _id
from .research_contracts import SUMMARY_BYTES

VERSION = 1


class CatalogError(ValueError):
    def __init__(self, code, message, **context):
        super().__init__(message)
        self.code, self.context = code, context


def _encode(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False, ensure_ascii=False)


def _hash(value):
    return sha256(_encode(value).encode()).hexdigest()


def _now():
    return datetime.now(timezone.utc).isoformat()


def _bounded_json(path, max_bytes=SUMMARY_BYTES):
    with Path(path).open('rb') as stream:
        raw = stream.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise CatalogError('RECORD_TOO_LARGE', 'Metadata exceeds byte budget', path=str(path))
    return json.loads(raw)


def _file_state(path):
    path = Path(path)
    try:
        stat = path.stat()
    except FileNotFoundError:
        return dict(path=str(path), missing=True)
    return dict(path=str(path),size=stat.st_size,mtime_ns=stat.st_mtime_ns,
                inode=stat.st_ino,device=stat.st_dev)


def _files_current(states):
    try:
        return all(_file_state(state['path']) == state for state in states)
    except OSError:
        return False


def _stamp(path):
    paths = [path, Path(str(path) + '-wal')]
    if path.name == 'index.sqlite3':
        paths.extend([path.parent/'runs',path.parent/'experiments'])
    return _hash([_file_state(p) for p in paths if p.exists()])


class Catalog:
    def __init__(self, path, create=False):
        self.path = Path(path).resolve()
        if create:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self._db(write=True) as db:
                schema = '''
                    CREATE TABLE IF NOT EXISTS meta(version INTEGER, identity TEXT, generation INTEGER);
                    CREATE TABLE IF NOT EXISTS sources(
                      id TEXT PRIMARY KEY, kind TEXT NOT NULL, path TEXT NOT NULL UNIQUE,
                      root TEXT NOT NULL, state TEXT NOT NULL, stamp TEXT, after_id TEXT,
                      cycle TEXT, refreshed TEXT, error TEXT);
                    CREATE TABLE IF NOT EXISTS entries(
                      store_id TEXT NOT NULL, record_id TEXT NOT NULL, record_kind TEXT NOT NULL,
                      fingerprint TEXT NOT NULL, summary TEXT NOT NULL, evidence TEXT NOT NULL,
                      cycle TEXT NOT NULL, model TEXT, status TEXT, qualification TEXT,
                      entry TEXT, timestamp TEXT, PRIMARY KEY(store_id,record_id),
                      FOREIGN KEY(store_id) REFERENCES sources(id));
                    CREATE INDEX IF NOT EXISTS entries_model ON entries(model,store_id,record_id);
                    CREATE INDEX IF NOT EXISTS entries_status ON entries(status,store_id,record_id);
                    CREATE INDEX IF NOT EXISTS entries_qualification ON entries(qualification,store_id,record_id);
                    CREATE INDEX IF NOT EXISTS entries_entry ON entries(entry,store_id,record_id);
                '''
                for statement in schema.split(';'):
                    if statement.strip():
                        db.execute(statement)
                if not db.execute('SELECT 1 FROM meta').fetchone():
                    db.execute('INSERT INTO meta VALUES(?,?,0)', (VERSION, uuid.uuid4().hex))
        with self._db() as db:
            row = db.execute('SELECT version FROM meta').fetchone()
            if row is None or row[0] != VERSION:
                raise CatalogError('UNSUPPORTED_SCHEMA', 'Unsupported catalog schema')

    @contextmanager
    def _db(self, write=False):
        db = sqlite3.connect(self.path if write else self.path.as_uri() + '?mode=ro',
                             uri=not write)
        db.row_factory = sqlite3.Row
        try:
            with db:
                db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
                yield db
        finally:
            db.close()

    def configure(self, manifest):
        """Register exact sources; changing a locator requires matching old receipt anchors."""
        if not isinstance(manifest,dict) or manifest.get('interface_version') != VERSION:
            raise CatalogError('INVALID_REGISTRY', 'Registry interface_version must be 1')
        for field,required in (('roots',{'id','path'}),('sources',{'id','kind','root','path'})):
            items = manifest.get(field)
            if not isinstance(items,list) or not all(isinstance(item,dict) and required <= item.keys()
                    and all(isinstance(item[key],str) and item[key] for key in required) for item in items):
                raise CatalogError('INVALID_REGISTRY', 'Registry requires explicit roots and sources',field=field)
        roots = { _id(item['id']): Path(item['path']).resolve() for item in manifest['roots'] }
        if len(roots) != len(manifest['roots']):
            raise CatalogError('INVALID_REGISTRY', 'Duplicate root IDs')
        sources = manifest['sources']
        if any(item['root'] not in roots for item in sources):
            raise CatalogError('INVALID_REGISTRY', 'Unknown registered root')
        if len({item['id'] for item in sources}) != len(sources):
            raise CatalogError('INVALID_REGISTRY', 'Duplicate source IDs')
        with self._db(write=True) as db:
            for item in sources:
                identifier = _id(item['id'])
                kind = item['kind']
                if kind not in {'tracker', 'report', 'maintenance'}:
                    raise CatalogError('INVALID_SOURCE_KIND', 'Unknown source kind', kind=kind)
                root = roots[item['root']]
                path = (root / item['path']).resolve()
                if not path.is_relative_to(root):
                    raise CatalogError('ROOT_ESCAPE', 'Source escapes registered root', store_id=identifier)
                old = db.execute('SELECT * FROM sources WHERE id=?', (identifier,)).fetchone()
                duplicate = next((row for row in db.execute('SELECT id,path FROM sources WHERE id!=?',
                                 (identifier,)) if os.path.normcase(row['path']) == os.path.normcase(str(path))), None)
                if duplicate:
                    raise CatalogError('DUPLICATE_SOURCE', 'Physical source already registered',
                                       store_id=duplicate['id'])
                if old and old['kind'] != kind:
                    raise CatalogError('SOURCE_KIND_CHANGED', 'Register a new ID for a different source type')
                if old and old['path'] != str(path):
                    self._relocation(db, identifier, kind, path)
                if old and old['path'] == str(path):
                    continue
                db.execute('''INSERT INTO sources(id,kind,path,root,state) VALUES(?,?,?,?,?)
                    ON CONFLICT(id) DO UPDATE SET path=excluded.path,root=excluded.root,
                    state='STALE',stamp=NULL,after_id=NULL,cycle=NULL''',
                           (identifier, kind, str(path), str(root), 'NEVER_REFRESHED'))
            db.execute('UPDATE meta SET generation=generation+1')
        return self.status()

    def _relocation(self, db, identifier, kind, path):
        count = db.execute('SELECT COUNT(*) FROM entries WHERE store_id=?',(identifier,)).fetchone()[0]
        if kind != 'tracker' or not count:
            raise CatalogError('MIGRATION_UNPROVABLE', 'Relocation requires verified Tracker receipt anchors')
        tracker = ExperimentTracker(path, readonly=True)
        anchors = db.execute('SELECT record_id,evidence FROM entries WHERE store_id=? ORDER BY record_id',
                             (identifier,))
        for anchor in anchors:
            record,_ = self._record(tracker, anchor['record_id'])
            if record['sha256'] != json.loads(anchor['evidence'])['sha256']:
                raise CatalogError('MIGRATION_CONFLICT', 'Relocated source does not match receipt anchors',
                                   store_id=identifier, run_id=anchor['record_id'])

    def status(self):
        with self._db() as db:
            meta = dict(db.execute('SELECT * FROM meta').fetchone())
            sources = [dict(row) for row in db.execute('SELECT * FROM sources ORDER BY id')]
            count = db.execute('SELECT COUNT(*) FROM entries').fetchone()[0]
        return dict(interface_version=VERSION, catalog=meta, sources=sources, record_count=count,
                    authority='SOURCE_RECEIPTS', coverage='EXPLICIT_REGISTERED_SOURCES')

    @staticmethod
    def _record(tracker, identifier):
        # Bound metadata reads before invoking the existing envelope/binding validator.
        record = tracker._validate(_bounded_json(tracker._path('runs', identifier)))
        definition = tracker._validate(_bounded_json(tracker._path('experiments', record['experiment_id'])))
        if (record['kind'] != 'runs' or record['id'] != identifier or
                definition['kind'] != 'experiments' or definition['id'] != record['experiment_id'] or
                record['payload']['definition_hash'] != definition['sha256']):
            raise CatalogError('RECEIPT_CONFLICT', 'Run and experiment binding mismatch')
        return record,definition

    def _tracker_page(self, source, after, limit, catalog_db):
        tracker = ExperimentTracker(source['path'], readonly=True)
        with tracker._db() as db:
            rows = db.execute("SELECT id,length(CAST(payload AS BLOB)) FROM records WHERE kind='runs' AND id>? ORDER BY id LIMIT ?",
                              (after or '', limit + 1)).fetchall()
            payloads = []
            for identifier,size in rows[:limit]:
                if size > SUMMARY_BYTES:
                    raise CatalogError('RECORD_TOO_LARGE', 'Indexed metadata exceeds byte budget')
                payloads.append((identifier,db.execute("SELECT payload FROM records WHERE kind='runs' AND id=?",(identifier,)).fetchone()[0]))
        records = []
        for identifier, payload in payloads:
            indexed = tracker._validate(json.loads(payload))
            record,definition = self._record(tracker, identifier)
            if indexed != record:
                raise CatalogError('SOURCE_INDEX_STALE', 'Source index differs from authoritative receipt',
                                   run_id=identifier)
            cached = catalog_db.execute('SELECT * FROM entries WHERE store_id=? AND record_id=?',
                                        (source['id'],identifier)).fetchone()
            if cached:
                old_evidence = json.loads(cached['evidence'])
                if (old_evidence['sha256'] == record['sha256'] and
                        old_evidence['definition_sha256'] == definition['sha256'] and
                        _files_current(old_evidence['observed_files'])):
                    records.append(dict(record_id=identifier,record_kind='run',summary=json.loads(cached['summary']),
                                        evidence=old_evidence,fingerprint=cached['fingerprint']))
                    continue
            run = record['payload']['run']
            value = definition['payload']
            parameters = {key: val for key, val in value['parameters'].items() if key != 'definition_sources'}
            summary = dict(run_id=identifier, experiment_id=record['experiment_id'], model=value['model'],
                           parameters=parameters, factors=value['factors'], dataset=value['dataset'],
                           windows=value['windows'], label=value['label'], costs=value['costs'],
                           financial_qualification=value['walk_forward'], status=run['status'],
                           test_status=run['test_status'], evidence_qualification=run['qualification'],
                           research_entry=run['validation'].get('research_entry'), code=run['code'],
                           prediction_metrics=run['prediction_metrics'], portfolio_metrics=run['portfolio_metrics'],
                           validation=run['validation'], artifacts=run['artifacts'], timestamp=run['timestamp'],
                           reproduction_command=run['command'])
            # Only existing bounded, known report projections; never arbitrary artifact traversal.
            from .research_discovery import _financial_summary
            summary['financial_results'] = _financial_summary(run)
            financial = summary['financial_results'] or {}
            candidates = [value['walk_forward'].get('qualification'),
                          run['validation'].get('financial_qualification'),
                          run['validation'].get('credit_qualification'),
                          financial.get('summary',{}).get('qualification'),
                          (financial.get('study') or {}).get('summary',{}).get('qualification')]
            summary['research_qualifications'] = sorted({v for v in candidates if isinstance(v,str)})
            outcome = run['validation'].get('outcome')
            outcome_reason = outcome.get('reason',outcome.get('error')) if isinstance(outcome,dict) else outcome
            summary['failure_reason'] = run['validation'].get('reason',outcome_reason)
            observed = [tracker._path('runs',identifier),tracker._path('experiments',record['experiment_id'])]
            compact = run['validation'].get('financial_summary_reference')
            if compact:
                observed.append(Path(run['validation']['results_directory']) / compact)
            reference = run['validation'].get('financial_result_reference')
            directory = run['validation'].get('results_directory')
            if directory and reference in {'report.json','study.json'}:
                observed.append(Path(directory) / reference)
                if reference == 'report.json' and run['validation'].get('research_entry') in {
                        'cross_strategy','model_drift','market_economics','strategy_package_replay'}:
                    observed.append(Path(directory) / 'study.json')
            evidence = dict(kind='tracker', run_id=identifier, sha256=record['sha256'],
                            experiment_id=record['experiment_id'], definition_sha256=definition['sha256'],
                            observed_files=[_file_state(path) for path in observed])
            records.append(dict(record_id=identifier, record_kind='run', summary=summary,
                                evidence=evidence, fingerprint=_hash(evidence)))
        return dict(records=records, next_cursor=rows[limit - 1][0] if len(rows) > limit else None)

    def refresh(self, max_records=1000, max_bytes=8388608, rebuild=False):
        if type(max_records) is not int or not 1 <= max_records <= 10000:
            raise CatalogError('INVALID_BUDGET', 'max_records must lie in [1,10000]')
        if type(max_bytes) is not int or max_bytes < SUMMARY_BYTES:
            raise CatalogError('INVALID_BUDGET', 'max_bytes must be at least 262144')
        processed, changed, consumed = 0, 0, 0
        with self._db(write=True) as db:
            sources = db.execute("SELECT * FROM sources ORDER BY CASE state WHEN 'REFRESHING' THEN 0 WHEN 'NEVER_REFRESHED' THEN 1 ELSE 2 END,refreshed,id").fetchall()
            if rebuild:
                db.execute('UPDATE sources SET stamp=NULL,after_id=NULL,cycle=NULL,state=\'STALE\'')
                sources = db.execute("SELECT * FROM sources ORDER BY CASE state WHEN 'REFRESHING' THEN 0 WHEN 'NEVER_REFRESHED' THEN 1 ELSE 2 END,refreshed,id").fetchall()
            for source in sources:
                if processed >= max_records or max_bytes - consumed < SUMMARY_BYTES:
                    break
                db.execute('SAVEPOINT source_refresh')
                changed_before, processed_before, consumed_before = changed, processed, consumed
                path = Path(source['path'])
                index = path / 'index.sqlite3' if source['kind'] == 'tracker' else path
                try:
                    if not index.is_file():
                        raise FileNotFoundError(str(index))
                    stamp = _stamp(index)
                    continuing = source['state'] == 'REFRESHING' and source['stamp'] == stamp
                    after = source['after_id'] if continuing else None
                    cycle = source['cycle'] if continuing else uuid.uuid4().hex
                    limit = min(1000, max_records - processed, max(1, (max_bytes - consumed) // SUMMARY_BYTES))
                    if source['kind'] == 'tracker':
                        page = self._tracker_page(source, after, limit, db)
                    else:
                        from .research_catalog_sources import source_records
                        page = source_records(source['kind'], path, after=after, limit=limit,
                                              max_bytes=SUMMARY_BYTES)
                    if _stamp(index) != stamp:
                        raise CatalogError('SOURCE_CHANGED', 'Source changed during refresh; retry refresh')
                    for item in page['records']:
                        summary = dict(item['summary'])
                        if item['record_kind'].startswith('maintenance_'):
                            summary['status'] = summary.get('state')
                            summary['failure_reason'] = summary.get('reason')
                        report_value = summary.get('report')
                        if isinstance(report_value,dict):
                            for field in ('status','qualification','hypothesis','reason','financial_status'):
                                if field in report_value:
                                    summary[field] = report_value[field]
                        encoded = _encode(summary)
                        size = len(encoded.encode())
                        if size > SUMMARY_BYTES:
                            raise CatalogError('SUMMARY_TOO_LARGE', 'Projected summary exceeds byte bound')
                        consumed += size
                        processed += 1
                        old = db.execute('SELECT fingerprint,summary FROM entries WHERE store_id=? AND record_id=?',
                                         (source['id'], item['record_id'])).fetchone()
                        fingerprint = item['fingerprint']
                        changed += old is None or old['fingerprint'] != fingerprint or old['summary'] != encoded
                        db.execute('''INSERT INTO entries VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                          ON CONFLICT(store_id,record_id) DO UPDATE SET
                          record_kind=excluded.record_kind,fingerprint=excluded.fingerprint,
                          summary=excluded.summary,evidence=excluded.evidence,cycle=excluded.cycle,
                          model=excluded.model,status=excluded.status,qualification=excluded.qualification,
                          entry=excluded.entry,timestamp=excluded.timestamp''',
                                   (source['id'], item['record_id'], item['record_kind'], fingerprint, encoded,
                                    _encode(item['evidence']), cycle,
                                    *[value if isinstance(value, str) else None for value in (
                                        summary.get('model'), summary.get('status'),
                                        summary.get('evidence_qualification', summary.get('qualification')),
                                        summary.get('research_entry'), summary.get('timestamp'))]))
                    cursor = page['next_cursor']
                    state = 'REFRESHING' if cursor is not None else 'CURRENT_AS_OF_REFRESH'
                    if cursor is None:
                        changed += db.execute('DELETE FROM entries WHERE store_id=? AND cycle!=?',
                                              (source['id'], cycle)).rowcount
                    db.execute('UPDATE sources SET state=?,stamp=?,after_id=?,cycle=?,refreshed=?,error=NULL WHERE id=?',
                               (state, stamp, cursor, cycle, _now(), source['id']))
                    db.execute('RELEASE source_refresh')
                except (OSError, ValueError, sqlite3.Error) as error:
                    db.execute('ROLLBACK TO source_refresh')
                    db.execute('RELEASE source_refresh')
                    changed, processed, consumed = changed_before, processed_before, consumed_before
                    state = 'UNAVAILABLE' if isinstance(error, OSError) else 'CORRUPT'
                    code = getattr(error, 'code', 'SOURCE_IO' if state == 'UNAVAILABLE' else 'INVALID_SOURCE')
                    db.execute('UPDATE sources SET state=?,error=?,after_id=NULL,cycle=NULL,refreshed=? WHERE id=?',
                               (state, _encode(dict(code=code, message=str(error))), _now(), source['id']))
            db.execute('UPDATE meta SET generation=generation+1')
        report = self.status()
        report.update(processed=processed, changed=changed, summary_bytes=consumed,
                      complete=all(s['state'] == 'CURRENT_AS_OF_REFRESH' for s in report['sources']))
        return report

    def _coverage(self, db):
        result = []
        for row in db.execute('SELECT * FROM sources ORDER BY id'):
            item = dict(store_id=row['id'], kind=row['kind'], state=row['state'], refreshed=row['refreshed'])
            if row['error']:
                item['error'] = json.loads(row['error'])
            index = Path(row['path']) / 'index.sqlite3' if row['kind'] == 'tracker' else Path(row['path'])
            try:
                if not index.is_file():
                    item['state'] = 'UNAVAILABLE'
                elif row['stamp'] and _stamp(index) != row['stamp']:
                    item['state'] = 'STALE'
            except OSError:
                item['state'] = 'UNAVAILABLE'
            result.append(item)
        return result

    @staticmethod
    def _observations(rows):
        observations = []
        for row in rows:
            evidence = json.loads(row['evidence'])
            for state in evidence.get('observed_files', []):
                try:
                    observations.append(_file_state(state['path']))
                except OSError:
                    observations.append(dict(path=state['path'], unavailable=True))
        return _hash(observations)

    def results(self, limit=50, after=None, filters=None):
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise CatalogError('INVALID_LIMIT', 'limit must lie in [1,1000]')
        filters = filters or {}
        clauses, values = [], []
        columns = {'store_id':'store_id', 'model':'model', 'status':'status',
                   'qualification':'qualification', 'entry':'entry', 'record_kind':'record_kind'}
        json_fields = {'parameters':'parameters', 'dataset':'dataset', 'windows':'windows',
                       'label':'label', 'costs':'costs', 'code':'code',
                       'hypothesis':'financial_qualification.estimand',
                       'failure_reason':'validation.reason', 'factor_id':'factors',
                       'financial_status':'financial_results.summary.financial_status'}
        for key, value in sorted(filters.items()):
            if key in columns:
                clauses.append(columns[key] + ' IS ?')
                values.append(value)
            elif key == 'text':
                if not isinstance(value,str) or not 1 <= len(value) <= 512:
                    raise CatalogError('INVALID_FILTER', 'text must be a string of 1 to 512 characters')
                clauses.append('instr(lower(summary),lower(?))>0')
                values.append(value)
            elif key == 'hypothesis':
                clauses.append("COALESCE(json_extract(summary,'$.hypothesis'),json_extract(summary,'$.financial_qualification.estimand')) IS ?")
                values.append(value)
            elif key == 'financial_status':
                clauses.append("COALESCE(json_extract(summary,'$.financial_status'),json_extract(summary,'$.financial_results.summary.financial_status')) IS ?")
                values.append(value)
            elif key == 'reason':
                clauses.append("COALESCE(json_extract(summary,'$.failure_reason'),json_extract(summary,'$.reason'),json_extract(summary,'$.validation.reason')) IS ?")
                values.append(value)
            elif key == 'financial_qualification':
                clauses.append("(EXISTS(SELECT 1 FROM json_each(entries.summary,'$.research_qualifications') q WHERE q.value IS ?) OR json_extract(summary,'$.qualification') IS ?)")
                values.extend([value,value])
            elif key == 'factor_id':
                clauses.append("EXISTS(SELECT 1 FROM json_each(entries.summary,'$.factors') f WHERE json_extract(f.value,'$.factor_id')=?)")
                values.append(value)
            elif key in json_fields:
                clauses.append('json_extract(summary,?) IS ?')
                values.extend(['$.' + json_fields[key], _encode(value) if isinstance(value, (list,dict)) else value])
            elif key.startswith(('parameter.', 'metric.', 'factor.')):
                name = key.split('.', 1)[1]
                if not name or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-' for c in name):
                    raise CatalogError('INVALID_FILTER', 'Invalid field name', field=key)
                if key.startswith('parameter.'):
                    clauses.append('json_extract(summary,?) IS ?')
                    values.extend(['$.parameters.' + name, _encode(value) if isinstance(value,(dict,list)) else value])
                elif key.startswith('metric.'):
                    clauses.append("COALESCE(json_extract(summary,?),json_extract(summary,?)) IS ?")
                    values.extend(['$.portfolio_metrics.'+name,'$.prediction_metrics.'+name,value])
                else:
                    if name not in {'version','definition_hash'}:
                        raise CatalogError('INVALID_FILTER', 'Unsupported factor field')
                    clauses.append('EXISTS(SELECT 1 FROM json_each(entries.summary,\'$.factors\') f WHERE json_extract(f.value,?)=?)')
                    values.extend(['$.'+name,value])
            else:
                raise CatalogError('INVALID_FILTER', 'Unsupported catalog filter', field=key)
        if any(not isinstance(value, (str, int, float, type(None))) or
               (type(value) is int and not -(2**63) <= value < 2**63) for value in values):
            raise CatalogError('INVALID_FILTER', 'Filter value must be a SQLite scalar within its numeric range')
        with self._db() as db:
            meta = dict(db.execute('SELECT * FROM meta').fetchone())
            coverage = self._coverage(db)
            binding = _hash(dict(filters=filters, coverage=coverage))
            start = ['', '']
            if after:
                try:
                    if len(after) > 4096:
                        raise ValueError('oversized cursor')
                    cursor = json.loads(base64.urlsafe_b64decode(after.encode()))
                    if (cursor['version'] != VERSION or cursor['catalog'] != meta['identity'] or
                            cursor['generation'] != meta['generation'] or cursor['binding'] != binding):
                        raise CatalogError('CURSOR_EXPIRED', 'Catalog, coverage or filters changed; restart pagination')
                    last = cursor['last']
                    previous_start = cursor['start']
                    if any(not isinstance(key, list) or len(key) != 2 or
                           not all(isinstance(v, str) for v in key) for key in (last, previous_start)):
                        raise ValueError('invalid key')
                    previous_clauses = clauses + ['(store_id,record_id)>(?,?)', '(store_id,record_id)<=(?,?)']
                    previous_rows = db.execute('SELECT * FROM entries WHERE ' + ' AND '.join(previous_clauses) +
                        ' ORDER BY store_id,record_id LIMIT 1001', values + previous_start + last).fetchall()
                    if len(previous_rows) > 1000 or self._observations(previous_rows) != cursor['observations']:
                        raise CatalogError('CURSOR_EXPIRED', 'Previous page evidence changed; restart pagination')
                    start = last
                except (KeyError, TypeError, ValueError) as error:
                    if isinstance(error, CatalogError):
                        raise
                    raise CatalogError('INVALID_CURSOR', 'Malformed catalog cursor') from error
                clauses.append('(store_id,record_id)>(?,?)')
                values.extend(last)
            sql = 'SELECT * FROM entries' + (' WHERE ' + ' AND '.join(clauses) if clauses else '')
            rows = db.execute(sql+' ORDER BY store_id,record_id LIMIT ?', values+[limit+1]).fetchall()
        records = [self._row(row) for row in rows[:limit]]
        stale_sources = {row['reference']['store_id'] for row in records if row['evidence_current'] is False}
        for source in coverage:
            if source['store_id'] in stale_sources and source['state'] == 'CURRENT_AS_OF_REFRESH':
                source['state'] = 'STALE'
        cursor = None
        if len(rows) > limit:
            cursor = base64.urlsafe_b64encode(_encode(dict(version=VERSION,catalog=meta['identity'],
                generation=meta['generation'],binding=binding,start=start,observations=self._observations(rows[:limit]),
                last=[rows[limit-1]['store_id'],rows[limit-1]['record_id']])).encode()).decode()
        return dict(interface_version=VERSION,records=records,next_cursor=cursor,coverage=coverage,
                    complete=all(s['state']=='CURRENT_AS_OF_REFRESH' for s in coverage),
                    authority='SOURCE_RECEIPTS', independence='HISTORICAL_DISCOVERY_NOT_NEW_OUT_OF_SAMPLE_EVIDENCE')

    @staticmethod
    def _row(row):
        evidence = json.loads(row['evidence'])
        states = evidence.get('observed_files')
        return dict(evidence_current=_files_current(states) if states is not None else None,reference=dict(store_id=row['store_id'],record_id=row['record_id'],
                                   record_kind=row['record_kind'],
                                   **({'run_id':row['record_id']} if row['record_kind']=='run' else {})),
                    summary=json.loads(row['summary']),evidence=evidence)

    def _resolve(self, store_id, run_id):
        with self._db() as db:
            source = db.execute('SELECT * FROM sources WHERE id=?', (_id(store_id),)).fetchone()
            row = db.execute('SELECT * FROM entries WHERE store_id=? AND record_id=?',
                             (store_id,_id(run_id))).fetchone()
        if source is None or row is None:
            raise CatalogError('NOT_FOUND', 'Registered run not found', store_id=store_id,run_id=run_id)
        if source['kind'] != 'tracker':
            raise CatalogError('NOT_A_TRACKER_RUN', 'Operation requires a native Tracker run')
        tracker = ExperimentTracker(source['path'],readonly=True)
        record,definition = self._record(tracker,run_id)
        evidence = json.loads(row['evidence'])
        if record['sha256'] != evidence['sha256'] or definition['sha256'] != evidence['definition_sha256']:
            raise CatalogError('STALE_RECEIPT', 'Authoritative receipt differs from indexed evidence')
        return tracker,record,definition

    def result(self, store_id, run_id):
        tracker,record,definition = self._resolve(store_id,run_id)
        from .research_discovery import result_summary
        return dict(interface_version=VERSION,reference=dict(store_id=store_id,run_id=run_id),
                    summary=result_summary(tracker,run_id,record=record),
                    evidence=dict(sha256=record['sha256'],definition_sha256=definition['sha256']))

    def reproduce(self, store_id, run_id):
        tracker,_,_ = self._resolve(store_id,run_id)
        return dict(interface_version=VERSION,reference=dict(store_id=store_id,run_id=run_id),
                    reproduction=tracker.reproduction(run_id), executes=False)

    @staticmethod
    def _references(refs, minimum, maximum):
        if (not isinstance(refs, list) or not minimum <= len(refs) <= maximum or
                any(not isinstance(ref, dict) or set(ref) != {'store_id', 'run_id'} or
                    not all(isinstance(value, str) for value in ref.values()) for ref in refs) or
                len({_encode(ref) for ref in refs}) != len(refs)):
            raise CatalogError('INVALID_REFERENCES', 'Distinct Store/Run references required')

    def compare(self, refs):
        from .tracker import comparison_report_records
        self._references(refs, 2, 100)
        entries = []
        for ref in refs:
            _,record,definition = self._resolve(ref['store_id'],ref['run_id'])
            entries.append((ref,record,definition['payload']))
        report = comparison_report_records(entries)
        report['interface_version'] = VERSION
        return report

    def reuse(self, refs):
        """Prove recorded execution/output identity within one total byte budget.

        Proof requires validation.execution_identity containing the exact recorded
        code object and command argv; repository hashes alone do not attest execution.
        """
        import re
        import stat

        self._references(refs, 2, 2)
        resolved = [self._resolve(ref['store_id'], ref['run_id']) for ref in refs]
        identities, gaps = [], []
        remaining = SUMMARY_BYTES

        def digest_valid(value):
            return isinstance(value, str) and re.fullmatch(r'[0-9a-f]{64}', value) is not None

        def gap(ref, field, code):
            gaps.append(dict(reference=ref, field=field, code=code))

        for ref, (_, record, definition) in zip(refs, resolved):
            run, value = record['payload']['run'], definition['payload']
            if run['validation'].get('strict_reuse', {}).get('supported') is False:
                gap(ref, 'validation.strict_reuse', 'RUNNER_STRICT_REUSE_UNSUPPORTED')
            required = {
                'status': run['status'] == 'SUCCEEDED',
                'code.commit': bool(run['code'].get('commit')),
                'code.tree': bool(run['code'].get('tree')),
                'code.clean': run['code'].get('dirty') is False,
                'command': bool(run['command']),
                'qualification': run.get('qualification') in {'SYNTHETIC', 'REAL_CANDIDATE', 'HISTORICAL_REUSE'},
                'sample_hash': isinstance(run['validation'].get('sample_hash'), str)
                    and run['validation']['sample_hash'] not in ('', 'UNKNOWN'),
                'evaluation': isinstance(run['validation'].get('evaluation'), dict)
                    and bool(run['validation']['evaluation']),
                'environment.dependencies': isinstance(run['environment'].get('dependencies'), dict)
                    and bool(run['environment']['dependencies'])
                    and all(isinstance(v, str) and v not in ('', 'UNKNOWN')
                            for v in run['environment']['dependencies'].values()),
                'environment.python': isinstance(run['environment'].get('python'), str)
                    and run['environment']['python'] not in ('', 'UNKNOWN'),
                'environment.device': isinstance(run['environment'].get('device'), str)
                    and run['environment']['device'] not in ('', 'UNKNOWN'),
                'randomness': isinstance(run['validation'].get('randomness_identity'), dict)
                    and bool(run['validation']['randomness_identity']),
                'dataset': bool(value['dataset']),
                'financial_protocol': bool(value['walk_forward']),
            }
            for field, ok in required.items():
                if not ok:
                    gap(ref, field, 'INSUFFICIENT_EXECUTION_EVIDENCE')
            if value['costs'] != {'mode': 'NOT_APPLICABLE_PREDICTION'}:
                evaluation = run['validation'].get('evaluation')
                for field in ('benchmark', 'capital_definition'):
                    identity = evaluation.get(field) if isinstance(evaluation, dict) else None
                    if identity in (None, '', 'UNKNOWN', {}, []):
                        gap(ref, 'evaluation.' + field, 'UNKNOWN_FINANCIAL_IDENTITY')
            execution = dict(code=run['code'], command=run['command'])
            if run['validation'].get('execution_identity') != execution:
                gap(ref, 'validation.execution_identity', 'MISSING_EXECUTED_IDENTITY')
            inputs = value['dataset'].get('inputs')
            if (not isinstance(inputs, dict) or not inputs
                    or not all(isinstance(v, dict) and digest_valid(v.get('sha256'))
                               for v in inputs.values())):
                gap(ref, 'dataset.inputs', 'MISSING_INPUT_CONTENT_IDENTITY')
            for name, text in value['parameters'].get('definition_sources', {}).items():
                item = inputs.get(name) if isinstance(inputs, dict) else None
                expected = item.get('sha256') if isinstance(item, dict) else None
                if not isinstance(text, str) or sha256(text.encode()).hexdigest() != expected:
                    gap(ref, 'definition_sources.' + name, 'EMBEDDED_INPUT_IDENTITY_UNPROVABLE')
            outputs = {}
            artifacts = run['artifacts']
            if not artifacts:
                gap(ref, 'artifacts', 'MISSING_OUTPUT_EVIDENCE')
            for name, artifact in sorted(artifacts.items()):
                field = 'artifacts.' + name
                expected = artifact.get('sha256')
                outputs[name] = dict(sha256=expected)
                if not digest_valid(expected):
                    gap(ref, field, 'MISSING_OUTPUT_CHECKSUM')
                    continue
                path = Path(artifact['path'])
                try:
                    import os
                    descriptor = os.open(path, os.O_RDONLY | getattr(os, 'O_NONBLOCK', 0)
                                         | getattr(os, 'O_BINARY', 0))
                    with os.fdopen(descriptor, 'rb') as stream:
                        metadata = os.fstat(stream.fileno())
                        if not stat.S_ISREG(metadata.st_mode):
                            gap(ref, field, 'OUTPUT_NOT_REGULAR_FILE')
                            continue
                        size = metadata.st_size
                        outputs[name]['size'] = size
                        declared = artifact.get('size')
                        if declared is not None and (type(declared) is not int or declared != size):
                            gap(ref, field, 'OUTPUT_SIZE_MISMATCH')
                        if size > remaining:
                            gap(ref, field, 'OUTPUT_EXCEEDS_VERIFICATION_BUDGET')
                            continue
                        content = stream.read(remaining)
                        remaining -= len(content)
                        if len(content) != size or sha256(content).hexdigest() != expected:
                            gap(ref, field, 'OUTPUT_INTEGRITY_MISMATCH')
                except OSError:
                    gap(ref, field, 'OUTPUT_UNAVAILABLE')
            identities.append(dict(definition=value, code=run['code'], command=run['command'],
                                   environment=run['environment'],
                                   randomness=run['validation'].get('randomness_identity'),
                                   evaluation={key:run['validation'][key] for key in ('sample_hash','evaluation')
                                               if key in run['validation']},
                                   qualification=run.get('qualification'),outputs=outputs))
        from .tracker import _comparison_differences
        differences = _comparison_differences(identities[0], identities[1], refs[1])
        # An unavailable file size is an evidence gap, not a measured difference.
        differences = [item for item in differences
                       if not (item['field'].startswith('/outputs/')
                               and item['field'].endswith('/size')
                               and (item['expected'] is None or item['actual'] is None))]
        outcome = 'NOT_IDENTICAL' if differences else ('UNPROVABLE' if gaps else 'PROVEN_IDENTICAL')
        return dict(interface_version=VERSION, outcome=outcome, references=refs,
                    differences=differences, evidence_gaps=gaps, automatic_reuse=False,
                    verification_bytes=SUMMARY_BYTES - remaining,
                    verification_byte_limit=SUMMARY_BYTES,
                    independence='HISTORICAL_REUSE_NOT_INDEPENDENT_OUT_OF_SAMPLE_EVIDENCE')
