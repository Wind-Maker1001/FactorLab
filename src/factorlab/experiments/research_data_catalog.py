"""Explicit registrations and a rebuildable, metadata-only SQLite asset index."""
from contextlib import contextmanager
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from urllib.parse import quote
import zipfile


KINDS = {'inventory', 'inventory_v2', 'catalog', 'csmar', 'version_store', 'governance'}


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _csv(path, required):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        if not set(required) <= set(reader.fieldnames or ()):
            raise ValueError(f'{path.name}: missing required columns')
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f'{path.name}: missing or excess cells')
            yield row


def _document(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def _identity(*parts):
    return ':'.join(quote(str(part), safe='') for part in parts)


class AssetCatalog:
    """Queries never create a database or inspect source assets.

    ``register`` records an origin; ``refresh`` imports it. ``asset_root`` is an
    explicit replacement base for relative payload locators, not an identity.
    """

    def __init__(self, path, *, readonly=False):
        self.path = Path(path).resolve()
        self.readonly = readonly

    @contextmanager
    def _connect(self, *, write=False):
        if write:
            if self.readonly:
                raise PermissionError('catalog is read-only')
            self.path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(self.path)
            connection.executescript('''
                CREATE TABLE IF NOT EXISTS roots (
                    root_id TEXT PRIMARY KEY, registration TEXT NOT NULL,
                    fingerprint TEXT, available INTEGER, refreshed_at TEXT);
                CREATE TABLE IF NOT EXISTS assets (
                    asset_id TEXT PRIMARY KEY, root_id TEXT NOT NULL,
                    source TEXT, data_type TEXT, market TEXT, record TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS asset_filters ON assets(source, data_type, market);
                CREATE INDEX IF NOT EXISTS asset_roots ON assets(root_id);
            ''')
        else:
            connection = sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True)
        connection.row_factory = sqlite3.Row
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def register(self, root_id, kind, path, *, asset_root=None, version=None, metadata=None):
        if not isinstance(root_id, str) or not root_id.strip() or kind not in KINDS:
            raise ValueError('nonempty root_id and supported kind required')
        registration = dict(root_id=root_id, kind=kind, path=str(Path(path).resolve()),
                            asset_root=str(Path(asset_root).resolve()) if asset_root is not None else None,
                            version=version, metadata={} if metadata is None else metadata)
        encoded = _json(registration)
        with self._connect(write=True) as db:
            saved = db.execute('SELECT registration FROM roots WHERE root_id=?', (root_id,)).fetchone()
            if saved is not None and saved['registration'] != encoded:
                db.execute('DELETE FROM assets WHERE root_id=?', (root_id,))
                db.execute('''UPDATE roots SET fingerprint=NULL, available=NULL, refreshed_at=NULL
                              WHERE root_id=?''', (root_id,))
            db.execute('''INSERT INTO roots(root_id, registration) VALUES (?, ?)
                ON CONFLICT(root_id) DO UPDATE SET registration=excluded.registration''', (root_id, encoded))
        return registration

    def roots(self):
        if not self.path.exists():
            return []
        with self._connect() as db:
            return [dict(json.loads(row['registration']), available=(None if row['available'] is None
                         else bool(row['available'])), refreshed_at=row['refreshed_at'])
                    for row in db.execute('SELECT * FROM roots ORDER BY root_id')]

    def _manifests(self, root):
        path, kind = Path(root['path']), root['kind']
        if kind == 'inventory':
            return [path]
        if kind == 'inventory_v2':
            directory = path if path.is_dir() else path.parent
            return [directory / 'files.csv', *([directory / 'archive_preview.csv']
                    if (directory / 'archive_preview.csv').exists() else [])]
        if kind == 'catalog':
            directory = path if path.is_dir() else path.parent
            return [directory / 'sources_manifest.csv', directory / 'dataset_registry.csv',
                    *(directory / name for name in ('license_scope_assessment.csv', 'license_evidence.json')
                      if (directory / name).exists())]
        if kind == 'csmar':
            return [path / 'catalog.json' if path.is_dir() else path]
        if kind == 'governance':
            if not (path / 'versions').is_dir():
                raise FileNotFoundError(path / 'versions')
            return sorted((path / 'versions').glob('*.json'))
        version = root['version']
        pointer = []
        if version is None:
            pointer = [path / 'LATEST']
            version = pointer[0].read_text(encoding='utf-8').strip()
        if not version or Path(version).name != version:
            raise ValueError('invalid version identifier')
        return pointer + [path / 'versions' / (version + '.json')]

    def refresh(self, root_id=None, *, force=False):
        if self.readonly:
            raise PermissionError('catalog is read-only')
        results = []
        with self._connect(write=True) as db:
            registrations = list(db.execute('SELECT * FROM roots' +
                                 (' WHERE root_id=?' if root_id is not None else '') + ' ORDER BY root_id',
                                 (root_id,) if root_id is not None else ()))
            if root_id is not None and not registrations:
                raise ValueError(f'Unknown catalog root: {root_id}')
            for saved in registrations:
                root = json.loads(saved['registration'])
                now = datetime.now(timezone.utc).isoformat()
                try:
                    if not Path(root['path']).exists():
                        raise FileNotFoundError(root['path'])
                    manifests = self._manifests(root)
                    fingerprint = _json([(str(p), p.stat().st_size, p.stat().st_mtime_ns)
                                         for p in manifests])
                except (FileNotFoundError, NotADirectoryError):
                    # Only the registered origin being absent is an offline root.
                    # Missing files inside an online origin are broken manifests.
                    if Path(root['path']).exists():
                        raise
                    db.execute('UPDATE roots SET available=0, refreshed_at=? WHERE root_id=?',
                               (now, root['root_id']))
                    results.append(dict(root_id=root['root_id'], state='UNAVAILABLE'))
                    continue
                if not force and saved['fingerprint'] == fingerprint:
                    db.execute('UPDATE roots SET available=1 WHERE root_id=?', (root['root_id'],))
                    results.append(dict(root_id=root['root_id'], state='UNCHANGED'))
                    continue
                db.execute('DELETE FROM assets WHERE root_id=?', (root['root_id'],))
                count = 0
                for record in self._records(root, manifests):
                    db.execute('INSERT INTO assets VALUES (?, ?, ?, ?, ?, ?)',
                               (record['asset_id'], root['root_id'], record['source'],
                                record['data_type'], record['market'], _json(record)))
                    count += 1
                db.execute('UPDATE roots SET fingerprint=?, available=1, refreshed_at=? WHERE root_id=?',
                           (fingerprint, now, root['root_id']))
                results.append(dict(root_id=root['root_id'], state='REFRESHED', assets=count))
        return dict(interface_version=1, roots=results)

    def rebuild(self):
        return self.refresh(force=True)

    def _base(self, root, identity, *, source=None, data_type=None, location=None, **claims):
        result = dict.fromkeys(('source', 'data_type', 'market', 'symbols', 'fields', 'start', 'end',
                                'version', 'gaps', 'coverage', 'license', 'provider', 'actual_source',
                                'frequency', 'price_adjustment', 'asset_class', 'security_ids',
                                'purposes', 'rights', 'field_semantics', 'lineage'))
        result.update(qualification={}, units={}, provenance=[], accessibility='NOT_CHECKED',
                      evidence='MANIFEST_CLAIM')
        result.update(root['metadata'])
        result.update(claims)
        result.update(asset_id=_identity(root['root_id'], identity), catalog_root=root['root_id'],
                      origin_asset_id=identity, source=source, data_type=data_type,
                      location=location or {})
        return result

    def _locator(self, root, path, *, relative=None, member=None):
        if root['asset_root'] is not None:
            if relative is None:
                raise ValueError('asset_root relocation requires a relative asset identity')
            path = str(Path(root['asset_root']) / relative)
        elif path and not Path(path).is_absolute():
            raise ValueError('relative payload locator requires an explicit asset_root')
        return dict(path=path, member=member)

    def _records(self, root, manifests):
        kind = root['kind']
        if kind == 'inventory':
            for row in _csv(manifests[0], ('source', 'asset', 'table')):
                if not row['source'] or not row['asset']:
                    raise ValueError('Inventory source and asset must be nonempty')
                schemas = json.loads(row['fields']) if row.get('fields', '').startswith('{') else {}
                headers = [schema['headers'] for schema in schemas.values()]
                yield self._base(root, _identity(row['source'], row['asset'], row.get('member', '')),
                    source=row['source'], data_type=row['table'] or None,
                    location=self._locator(root, row['asset'], relative=row['asset'], member=row.get('member') or None),
                    fields=headers[0] if headers and all(h == headers[0] for h in headers) else None,
                    start=row.get('date_min') or None, end=row.get('date_max') or None,
                    version=row.get('historical_sha256') or None,
                    qualification=dict(stable_identity=row.get('stable_identity'), historical_pit=None),
                    provenance=[dict(manifest=str(manifests[0]), record=row)])
        elif kind == 'inventory_v2':
            # Archive-member identities use source + relative archive path, never its absolute locator.
            archives = {}
            for row in _csv(manifests[0], ('source', 'relative_path', 'absolute_path')):
                archives[(row['source'], row['absolute_path'])] = row['relative_path']
                yield self._base(root, _identity(row['source'], row['relative_path']), source=row['source'],
                    location=self._locator(root, row['absolute_path'], relative=row['relative_path']),
                    provenance=[dict(manifest=str(manifests[0]), record=row)])
            if len(manifests) > 1:
                for row in _csv(manifests[1], ('source', 'archive', 'member')):
                    relative = archives[(row['source'], row['archive'])]
                    yield self._base(root, _identity(row['source'], relative, row['member']), source=row['source'],
                        location=self._locator(root, row['archive'], relative=relative, member=row['member']),
                        provenance=[dict(manifest=str(manifests[1]), record=row)])
        elif kind == 'catalog':
            license_metadata = {}
            for manifest in manifests[2:]:
                category = 'assessments' if manifest.suffix == '.csv' else 'evidence'
                rows = (_csv(manifest, ('source',)) if category == 'assessments'
                        else _document(manifest)['records'])
                for row in rows:
                    source = row.get('source')
                    if source:
                        license_metadata.setdefault(source, {}).setdefault(category, []).append(
                            dict(manifest=str(manifest), record=row))
            for manifest, identity_column in zip(manifests[:2], ('source_id', 'dataset_id')):
                for row in _csv(manifest, (identity_column, 'source', 'logical_table')):
                    identity = row[identity_column]
                    if not identity:
                        raise ValueError('catalog identity must be nonempty')
                    location = dict(manifest=str(manifest))
                    if identity_column == 'source_id':
                        location.update(self._locator(root, row['raw_path'],
                            relative=row.get('relative_path'), member=row.get('archive_member') or None))
                    source_license = license_metadata.get(row['source'], {})
                    yield self._base(root, identity, source=row['source'], data_type=row['logical_table'] or None,
                        location=location, license=row.get('license_scope') or None,
                        rights=dict(scope=row.get('license_scope'), verified=row.get('license_verified'),
                                    **{key: [entry['record'] for entry in entries]
                                       for key, entries in source_license.items()}),
                        version=row.get('provider_data_version'), dataset_id=row.get('dataset_id'),
                        qualification=dict(pit_status=row.get('pit_status'), admission_status=row.get('admission_status')),
                        provenance=[dict(manifest=str(manifest), record=row),
                                    *(entry for entries in source_license.values() for entry in entries)])
        elif kind == 'version_store':
            from factorlab.research.data_versions import DataVersionStore
            manifest = DataVersionStore(root['path']).manifest(manifests[-1].stem)
            for key, partition in manifest['partitions'].items():
                symbol, data_type, month = key.split('/')
                identity = manifest['symbols'][symbol].get('source_identity', manifest['source_identity'])
                identity = identity | manifest.get('dataset_sources', {}).get(data_type, {})
                yield self._base(root, key, source=identity.get('provider'), data_type=data_type,
                    provider=identity.get('provider'), actual_source=identity.get('actual_source'),
                    market=identity.get('market'), symbols=[symbol], fields=partition.get('fields'),
                    start=partition['first'], end=partition['last'], version=manifest['version_id'],
                    location=self._locator(dict(root, asset_root=root['asset_root'] or root['path']),
                                           partition['path'], relative=partition['path']),
                    dataset_id=data_type,
                    frequency=partition.get('frequency', '1h' if data_type == 'bars_1h'
                                            else manifest.get('dataset_sources', {}).get(data_type, {}).get('frequency')),
                    units=partition.get('units', identity.get('metric_units', {})),
                    price_adjustment=identity.get('price_adjustment'), license=identity.get('license'),
                    qualification={k: identity.get(k) for k in ('historical_pit', 'pit_status', 'knowledge_time')},
                    gaps=partition.get('gaps'), coverage=partition.get('coverage'),
                    lineage=dict(parent=manifest.get('parent_version'), version=manifest['version_id']),
                    provenance=[dict(manifest=str(manifests[-1]), source_identity=identity)])
        elif kind == 'csmar':
            document = _document(manifests[0])
            for source in document['sources']:
                for member in source['members']:
                    schemas = list(member.get('schemas', {}).values())
                    headers = [s['headers'] for s in schemas]
                    units = [dict(zip(s['headers'], s['units'])) for s in schemas]
                    yield self._base(root, _identity(source['name'], member['name']), source='CSMAR',
                        provider='CSMAR', data_type=member.get('family'),
                        location=self._locator(root, source['path'], relative=source['name'], member=member['name']),
                        fields=headers[0] if headers and all(h == headers[0] for h in headers) else None,
                        units=units[0] if units and all(u == units[0] for u in units) else {},
                        symbols=member.get('codes'), start=member.get('date_min'), end=member.get('date_max'),
                        version=source.get('supplier_vintage'), coverage=member.get('coverage_status'),
                        provenance=[dict(manifest=str(manifests[0]), source_sha256=source.get('sha256'),
                                         member_sha256=member.get('sha256'))])
        else:
            for path in manifests:
                document = _document(path)
                if root['version'] is not None and document['version'] != root['version']:
                    continue
                metadata = document['metadata']
                yield self._base(root, _identity(*(document[k] for k in ('source', 'version', 'kind', 'symbol'))),
                    source=document['source'], data_type=document['kind'], symbols=[document['symbol']],
                    start=document['start'], end=document['end'], version=document['version'],
                    location=self._locator(dict(root, asset_root=root['asset_root'] or root['path']),
                        document['table_sha256'] + '.bin', relative='tables/' + document['table_sha256'] + '.bin'),
                    field_semantics=metadata.get('field_semantics'), units=metadata.get('units', {}),
                    qualification=dict(historical_pit=None, availability=document['availability']),
                    lineage=dict(predecessor=document['predecessor']),
                    provenance=[dict(manifest=str(path), metadata=metadata, artifacts=document['artifacts'])])

    def iter_assets(self, source=None, data_type=None, market=None):
        if not self.path.is_file():
            raise ValueError('Catalog index is absent: register and refresh an explicit origin first')
        filters = {key: value for key, value in dict(source=source, data_type=data_type, market=market).items()
                   if value is not None}
        where = ' WHERE ' + ' AND '.join('a.' + key + '=?' for key in filters) if filters else ''
        with self._connect() as db:
            for row in db.execute('SELECT a.record, r.available FROM assets a JOIN roots r USING(root_id)' +
                                  where + ' ORDER BY a.asset_id', tuple(filters.values())):
                record = json.loads(row['record'])
                record['root_registered'] = True
                record['root_available'] = bool(row['available'])
                if not row['available']:
                    record['accessibility'] = 'ACCESS_UNAVAILABLE'
                yield record

    def query(self, limit=50, offset=0, source=None, data_type=None, market=None):
        from itertools import islice
        if type(limit) is not int or not 1 <= limit <= 1000 or type(offset) is not int or offset < 0:
            raise ValueError('limit must be 1..1000 and offset must be nonnegative integers')
        records = list(islice(self.iter_assets(source, data_type, market), offset, offset + limit + 1))
        return dict(interface_version=1, assets=records[:limit], next_offset=offset + limit
                    if len(records) > limit else None, scope='REGISTERED_CATALOG', roots=self.roots())

    def check_access(self, asset_ids):
        """Persist access observations for at most 100 selected files/members."""
        if not isinstance(asset_ids, (list, tuple)) or len(asset_ids) > 100:
            raise ValueError('asset_ids must be a list of at most 100 IDs')
        results = []
        if not asset_ids:
            return dict(interface_version=1, assets=[])
        with self._connect(write=True) as db:
            for identity in asset_ids:
                row = db.execute('SELECT record FROM assets WHERE asset_id=?', (identity,)).fetchone()
                if row is None:
                    raise ValueError(f'Unknown catalog asset: {identity}')
                record = json.loads(row['record'])
                location = record['location']
                state = 'NO_PAYLOAD_LOCATOR'
                if location.get('path'):
                    try:
                        if location.get('member'):
                            with zipfile.ZipFile(location['path']) as archive:
                                with archive.open(location['member']) as stream:
                                    stream.read(1)
                        else:
                            with Path(location['path']).open('rb') as stream:
                                stream.read(1)
                        state = 'READABLE'
                    except FileNotFoundError:
                        state = 'MISSING'
                    except PermissionError:
                        state = 'PERMISSION_DENIED'
                    except KeyError:
                        if not location.get('member'):
                            raise
                        state = 'MEMBER_MISSING'
                checked_at = datetime.now(timezone.utc).isoformat()
                record.update(accessibility=state, checked_at=checked_at)
                db.execute('UPDATE assets SET record=? WHERE asset_id=?', (_json(record), identity))
                results.append(dict(asset_id=identity, accessibility=state, checked_at=checked_at))
        return dict(interface_version=1, assets=results)
