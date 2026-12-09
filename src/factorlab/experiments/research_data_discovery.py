"""Explicit, metadata-only discovery over existing research data inventories."""
import csv
import json
from datetime import datetime, timedelta, timezone
from itertools import islice
from pathlib import Path


MATCH_STATES = ('EXACT_MATCH', 'PARTIAL_MATCH', 'HISTORICAL_QUALIFICATION_INSUFFICIENT',
                'MISSING_FIELDS', 'VERSION_INCOMPATIBLE', 'NO_MATCH', 'UNCONFIRMED',
                'UNIT_INCOMPATIBLE', 'PRICE_ADJUSTMENT_INCOMPATIBLE',
                'ACCESS_UNAVAILABLE', 'LICENSE_RESTRICTED')
_REGULAR_STEPS = {'1h': timedelta(hours=1), '1min': timedelta(minutes=1),
                  '5min': timedelta(minutes=5), '1d': timedelta(days=1)}
_UNAVAILABLE = {'ACCESS_UNAVAILABLE', 'MISSING', 'MEMBER_MISSING',
                'PERMISSION_DENIED', 'NOT_ACCESSIBLE'}
_PRIORITY = ('NO_MATCH', 'VERSION_INCOMPATIBLE', 'ACCESS_UNAVAILABLE', 'LICENSE_RESTRICTED',
             'UNIT_INCOMPATIBLE', 'PRICE_ADJUSTMENT_INCOMPATIBLE', 'MISSING_FIELDS',
             'HISTORICAL_QUALIFICATION_INSUFFICIENT', 'UNCONFIRMED', 'PARTIAL_MATCH')


def _state(diagnostics):
    states = {row['state'] for row in diagnostics}
    return next((state for state in _PRIORITY if state in states), 'EXACT_MATCH')


def _page(rows, *, limit, offset):
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError('limit must be an integer in [1, 1000]')
    if type(offset) is not int or offset < 0:
        raise ValueError('offset must be a nonnegative integer')
    selected = list(islice(rows, offset, offset + limit + 1))
    return dict(interface_version=1, assets=selected[:limit],
                next_offset=offset + limit if len(selected) > limit else None)


def inventory_assets(path, *, limit=50, offset=0, source=None, data_type=None):
    """Stream the existing governance inventory CSV without opening source assets.

    Inventory claims are not live accessibility checks or certified coverage.
    Offset counts filtered rows. Only one lookahead row is retained.
    """
    path = Path(path)

    def rows(stream):
        for row in stream:
            if None in row or any(value is None for value in row.values()):
                raise ValueError('Inventory record has missing or excess cells')
            if not row['source'] or not row['asset']:
                raise ValueError('Inventory source and asset must be nonempty')
            if source is not None and row['source'] != source:
                continue
            if data_type is not None and row['table'] != data_type:
                continue
            schemas = json.loads(row['fields']) if row.get('fields', '').startswith('{') else None
            if schemas is not None and any(not isinstance(schema, dict) or
                    not isinstance(schema.get('headers'), list) or
                    not all(isinstance(field, str) for field in schema['headers'])
                    for schema in schemas.values()):
                raise ValueError('Inventory fields must map schema names to string header lists')
            headers = ([schema['headers'] for schema in schemas.values()] if schemas else [])
            fields = headers[0] if headers and all(h == headers[0] for h in headers) else None
            license_info = ('LICENSED_INSTITUTION_SCOPE; REDISTRIBUTION_NOT_ESTABLISHED'
                            if row['source'] == 'CSMAR' else None)
            yield dict(asset_id=':'.join([row['source'], row['asset'], row.get('member', '')]),
                       source=row['source'], data_type=row['table'] or None,
                       market=None, symbols=None, fields=fields,
                       field_claim=row.get('fields') or None,
                       start=row.get('date_min') or None, end=row.get('date_max') or None,
                       version=row.get('historical_sha256') or None,
                       location=dict(inventory=str(path.resolve()), asset=row['asset'],
                                     member=row.get('member') or None),
                       qualification=dict(historical_pit=None, stable_identity=row.get('stable_identity')),
                       update_status=row.get('status'), gaps=None,
                       license=license_info,
                       license_reference='docs/validation/p21-01/local-assets.md' if license_info else None,
                       accessibility='NOT_CHECKED', evidence='INVENTORY_CLAIM')

    with path.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        if not {'source', 'asset', 'table'} <= set(reader.fieldnames or ()):
            raise ValueError('Inventory requires source, asset and table columns')
        return _page(rows(reader), limit=limit, offset=offset)


def version_assets(root, *, version=None, limit=50, offset=0, source=None, data_type=None):
    """Read one verified DataVersionStore manifest; never decode/hash partitions.

    A request without ``version`` selects the store's existing LATEST pointer.
    Partition field schemas and historical availability are unknown unless the
    manifest actually declares them. Coverage is first/last observed, not listing
    history or a claim of complete requested coverage.
    """
    from factorlab.research.data_versions import DataVersionStore
    root = Path(root).resolve()
    manifest = DataVersionStore(root).manifest(version)

    def rows():
        for key, partition in manifest['partitions'].items():
            symbol, kind, month = key.split('/')
            identity = manifest['symbols'][symbol].get('source_identity', manifest['source_identity'])
            identity = identity | manifest.get('dataset_sources', {}).get(kind, {})
            provider = identity.get('provider')
            if source is not None and source != provider:
                continue
            if data_type is not None and data_type != kind:
                continue
            yield dict(asset_id=key, source=provider, data_type=kind, market=identity.get('market'),
                       symbols=[symbol], fields=partition.get('fields'),
                       frequency=partition.get('frequency', '1h' if kind == 'bars_1h' else None),
                       units=partition.get('units', identity.get('metric_units')),
                       dataset_id=kind, lineage=dict(parent=manifest.get('parent_version')),
                       start=partition['first'], end=partition['last'], version=manifest['version_id'],
                       location=dict(root=str(root), path=partition['path'],
                                     manifest=str(root / 'versions' / (manifest['version_id'] + '.json'))),
                       qualification=dict(historical_pit=identity.get('historical_pit'),
                                          pit_status=identity.get('pit_status'),
                                          knowledge_time=identity.get('knowledge_time'),
                                          provenance_status=manifest.get('provenance_status')),
                       update_status=manifest.get('change_kind'), gaps=partition.get('gaps'),
                       coverage=partition.get('coverage'), rows=partition.get('rows'),
                       license=identity.get('license'), accessibility='NOT_CHECKED',
                       evidence='IDENTITY_VERIFIED_VERSION_MANIFEST')
    return _page(rows(), limit=limit, offset=offset)


def hub_capabilities(hub):
    """Source support is not an assertion that any data asset exists."""
    return dict(interface_version=1, sources={name: sorted(kinds)
                for name, kinds in hub.capabilities().items()}, evidence='ADAPTER_CAPABILITIES_ONLY')


def _instant(value):
    """Date-only coverage boundaries mean UTC midnight; timestamps need an offset."""
    if not isinstance(value, str) or not value:
        raise ValueError('Time boundaries must be nonempty ISO strings')
    instant = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if len(value) == 10:
        return instant.replace(tzinfo=timezone.utc)
    if instant.tzinfo is None:
        raise ValueError('Timestamp boundaries require an explicit timezone')
    return instant


def _validate_requirement(requirement):
    allowed = {'source', 'data_type', 'market', 'symbols', 'fields', 'start', 'end',
               'version', 'historical_pit', 'license', 'frequency', 'units',
               'price_adjustment', 'purpose', 'security_ids', 'accessibility',
               'asset_class', 'actual_source', 'end_exclusive'}
    if not isinstance(requirement, dict) or set(requirement) - allowed:
        raise ValueError('Unsupported data requirement fields')
    for field in ('source', 'data_type', 'market', 'version', 'license', 'frequency',
                  'price_adjustment', 'purpose', 'accessibility', 'asset_class', 'actual_source'):
        if field in requirement and (not isinstance(requirement[field], str) or not requirement[field].strip()):
            raise ValueError(field + ' must be a nonempty string')
    for field in ('start', 'end'):
        if field in requirement:
            _instant(requirement[field])
    for field in ('fields', 'symbols', 'security_ids'):
        if field in requirement and (not isinstance(requirement[field], list)
                or any(not isinstance(value, str) for value in requirement[field])):
            raise ValueError(field + ' must be a list of strings')
    if 'units' in requirement and (not isinstance(requirement['units'], dict)
            or any(not isinstance(key, str) or not key or not isinstance(unit, str) or not unit
                   for key, unit in requirement['units'].items())):
        raise ValueError('units must map field names to nonempty unit strings')
    if 'end_exclusive' in requirement and type(requirement['end_exclusive']) is not bool:
        raise ValueError('end_exclusive must be boolean')
    if 'historical_pit' in requirement and type(requirement['historical_pit']) is not bool:
        raise ValueError('historical_pit must be boolean')
    if 'start' in requirement and 'end' in requirement and _instant(requirement['start']) > _instant(requirement['end']):
        raise ValueError('start must not exceed end')


def match_asset(asset, requirement):
    """Match declared metadata only; never infer historical PIT or asset usability."""
    _validate_requirement(requirement)
    diagnostics = []

    def issue(field, state, expected, actual):
        diagnostics.append(dict(field=field, state=state, expected=expected, actual=actual))

    if asset.get('accessibility') in _UNAVAILABLE and 'accessibility' not in requirement:
        issue('accessibility', 'ACCESS_UNAVAILABLE', 'READABLE', asset['accessibility'])

    for field, expected in requirement.items():
        if field == 'end_exclusive':
            continue
        actual = (asset.get('qualification', {}).get(field) if field == 'historical_pit'
                  else asset.get('purposes') if field == 'purpose' else asset.get(field))
        if field == 'units':
            for name, unit in expected.items():
                observed = (actual or {}).get(name)
                if observed != unit:
                    issue('units.' + name, 'UNCONFIRMED' if observed is None else
                          'UNIT_INCOMPATIBLE', unit, observed)
        elif field == 'purpose':
            if actual is None:
                issue(field, 'UNCONFIRMED', expected, None)
            elif expected not in actual:
                issue(field, 'LICENSE_RESTRICTED', expected, actual)
        elif field == 'accessibility':
            if actual in _UNAVAILABLE:
                issue(field, 'ACCESS_UNAVAILABLE', expected, actual)
            elif actual in (None, 'UNKNOWN', 'NOT_CHECKED', 'EXISTS'):
                issue(field, 'UNCONFIRMED', expected, actual)
            elif actual != expected:
                issue(field, 'ACCESS_UNAVAILABLE', expected, actual)
        elif field == 'historical_pit':
            if type(expected) is not bool:
                raise ValueError('historical_pit must be boolean')
            if not expected:
                continue
            if actual is not True:
                issue(field, 'HISTORICAL_QUALIFICATION_INSUFFICIENT', expected, actual)
        elif actual is None or actual == 'UNKNOWN':
            issue(field, 'UNCONFIRMED', expected, actual)
        elif field in {'fields', 'symbols', 'security_ids'}:
            if not isinstance(expected, list) or any(not isinstance(v, str) for v in expected):
                raise ValueError(field + ' must be a list of strings')
            missing = sorted(set(expected) - set(actual))
            if missing:
                issue(field, 'MISSING_FIELDS' if field == 'fields' else 'PARTIAL_MATCH', missing, actual)
        elif field in {'start', 'end'}:
            boundary = _instant(actual)
            if field == 'end' and requirement.get('end_exclusive', False):
                boundary += _REGULAR_STEPS.get(asset.get('frequency'), timedelta(0))
            if (boundary > _instant(expected) if field == 'start'
                    else boundary < _instant(expected)):
                issue(field, 'PARTIAL_MATCH', expected, actual)
        elif actual != expected:
            state = {'version': 'VERSION_INCOMPATIBLE', 'license': 'LICENSE_RESTRICTED',
                     'price_adjustment': 'PRICE_ADJUSTMENT_INCOMPATIBLE'}.get(field, 'NO_MATCH')
            issue(field, state, expected, actual)
    if requirement.get('start') is not None or requirement.get('end') is not None:
        gaps = asset.get('gaps')
        if gaps is None:
            issue('gaps', 'UNCONFIRMED', [], None)
        elif gaps:
            relevant = [gap for gap in gaps
                        if ('start' not in requirement or _instant(gap) >= _instant(requirement['start']))
                        and ('end' not in requirement or
                             (_instant(gap) < _instant(requirement['end'])
                              if requirement.get('end_exclusive', False) else
                              _instant(gap) <= _instant(requirement['end'])))]
            if relevant:
                issue('gaps', 'PARTIAL_MATCH', [], relevant)
    return dict(asset_id=asset['asset_id'], state=_state(diagnostics),
                diagnostics=diagnostics, asset=asset,
                match_scope='DECLARED_METADATA_COMPATIBILITY_ONLY',
                accessibility=asset.get('accessibility', 'NOT_CHECKED'), usable=None)


def match_assets(assets, requirement):
    """Match an already bounded candidate page; never silently choose a source."""
    _validate_requirement(requirement)
    results = [match_asset(asset, requirement) for asset in assets]
    return dict(interface_version=1, state='NO_MATCH' if not results else 'CANDIDATES',
                candidates=results, requirement=requirement, automatic_selection=False)


def _coverage(rows, requirement):
    """Prove regular observations only; event envelopes never imply a grid."""
    step = _REGULAR_STEPS.get(rows[0].get('frequency'))
    if step is None:
        return dict(state='UNCONFIRMED', reason='NO_REGULAR_OBSERVATION_COVERAGE_CONTRACT',
                    missing_intervals=None)
    begin = _instant(requirement['start'])
    stop = _instant(requirement['end'])
    if not requirement.get('end_exclusive', False):
        stop += step
    intervals = []
    for row in rows:
        if row.get('start') is None or row.get('end') is None or row.get('gaps') is None:
            return dict(state='UNCONFIRMED', reason='OBSERVATION_COVERAGE_UNKNOWN',
                        missing_intervals=None)
        left, right = _instant(row['start']), _instant(row['end']) + step
        # An offset grid cannot establish observations on the requested grid.
        if (left - begin) % step:
            return dict(state='UNCONFIRMED', reason='OBSERVATION_GRID_ALIGNMENT_UNKNOWN',
                        missing_intervals=None)
        for gap in sorted({_instant(value) for value in row['gaps']}):
            if left <= gap < right:
                intervals.append((left, gap))
                left = gap + step
        intervals.append((left, right))
    cursor, missing = begin, []
    for left, right in sorted(intervals):
        left, right = max(left, begin), min(right, stop)
        if right <= left or right <= cursor:
            continue
        if left > cursor:
            missing.append(dict(start=cursor.isoformat(), end=left.isoformat(), end_exclusive=True))
        cursor = max(cursor, right)
    if cursor < stop:
        missing.append(dict(start=cursor.isoformat(), end=stop.isoformat(), end_exclusive=True))
    return dict(state='PARTIAL_MATCH' if missing else 'EXACT_MATCH',
                missing_intervals=missing, evidence='REGULAR_OBSERVATIONS_WITH_EXPLICIT_GAPS')


def _supports_request(row, requirement):
    for field in ('symbols', 'security_ids'):
        if requirement.get(field) and row.get(field) is not None:
            if not set(requirement[field]).intersection(row[field]):
                return False
    if 'start' in requirement and row.get('end') is not None:
        if _instant(row['end']) < _instant(requirement['start']):
            return False
    if 'end' in requirement and row.get('start') is not None:
        start, end = _instant(row['start']), _instant(requirement['end'])
        if start > end or (requirement.get('end_exclusive', False) and start == end):
            return False
    return True


def match_catalog(assets, requirement, *, limit=50, offset=0):
    """Match entire registered metadata scope, displaying bounded candidate groups.

    Only explicitly compatible partitions of one version and source are grouped.
    No automatic source selection, unit conversion or historical qualification.
    """
    _validate_requirement(requirement)
    _page(iter(()), limit=limit, offset=offset)
    groups, examined = {}, 0
    contract_fields = ('catalog_root', 'source', 'actual_source', 'data_type', 'version',
                       'dataset_id', 'lineage', 'market', 'frequency', 'fields', 'units',
                       'price_adjustment', 'qualification', 'purposes', 'license',
                       'field_semantics', 'security_ids', 'asset_class')
    for asset in assets:
        examined += 1
        key = json.dumps([asset.get(name) for name in contract_fields], sort_keys=True)
        # Unknown dataset/version identity must not combine unrelated records.
        if asset.get('version') is None or not (asset.get('dataset_id') or asset.get('lineage')):
            key += ':' + asset['asset_id']
        groups.setdefault(key, []).append(asset)

    def candidates():
        for rows in groups.values():
            first = rows[0]
            combined = dict(first)
            combined.update(asset_id=None, location=None, start=None, end=None,
                            accessibility='NOT_CHECKED')
            combined['symbols'] = (sorted({symbol for row in rows for symbol in row['symbols']})
                                   if all(row.get('symbols') is not None for row in rows) else None)
            base = {key: value for key, value in requirement.items()
                    if key not in {'start', 'end', 'end_exclusive', 'accessibility'}}
            supporting = [row for row in rows if _supports_request(row, requirement)]
            metadata = dict(combined)
            metadata.pop('accessibility', None)
            result = match_asset(metadata, base)
            diagnostics = result['diagnostics']
            coverage = {}
            if 'start' in requirement and 'end' in requirement:
                symbols = requirement.get('symbols') or combined.get('symbols')
                if symbols is None:
                    diagnostics.append(dict(field='coverage', state='UNCONFIRMED',
                                            expected='PER_SECURITY_COVERAGE', actual=None))
                else:
                    for symbol in symbols:
                        selected = [row for row in supporting if symbol in (row.get('symbols') or [])]
                        report = (_coverage(selected, requirement) if selected else
                                  dict(state='PARTIAL_MATCH', reason='SECURITY_NOT_COVERED',
                                       missing_intervals=[dict(start=requirement['start'],
                                           end=requirement['end'],
                                           end_exclusive=requirement.get('end_exclusive', False))]))
                        coverage[symbol] = report
                        if report['state'] != 'EXACT_MATCH':
                            diagnostics.append(dict(field='coverage.' + symbol, state=report['state'],
                                                    expected='COMPLETE_REQUEST', actual=report))
            elif 'start' in requirement or 'end' in requirement:
                diagnostics.append(dict(field='coverage', state='UNCONFIRMED',
                                        expected='BOTH_REQUEST_BOUNDARIES', actual=None))
            for row in supporting:
                access = row.get('accessibility', 'NOT_CHECKED')
                if access in _UNAVAILABLE:
                    diagnostics.append(dict(field='accessibility', state='ACCESS_UNAVAILABLE',
                                            expected='READABLE', actual=access))
                elif 'accessibility' in requirement:
                    diagnostics.extend(match_asset(row, {'accessibility': requirement['accessibility']})
                                       ['diagnostics'])
            result.update(state=_state(diagnostics), asset=combined, coverage=coverage,
                          asset_ids=[row['asset_id'] for row in supporting],
                          bindings=[dict(asset_id=row['asset_id'], version=row.get('version'),
                                         location=row.get('location'),
                                         accessibility=row.get('accessibility', 'NOT_CHECKED'))
                                    for row in supporting],
                          match_scope='REGISTERED_COMPATIBLE_PARTITIONS', usable=None)
            yield result

    selected = list(islice(candidates(), offset, offset + limit + 1))
    return dict(interface_version=1, state='CANDIDATES' if groups else 'NO_MATCH',
                candidates=selected[:limit], next_offset=offset + limit if len(selected) > limit else None,
                candidate_scope='ALL_REGISTERED_ASSETS', examined_assets=examined,
                candidate_groups=len(groups), requirement=requirement, automatic_selection=False)
