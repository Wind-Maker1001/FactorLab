"""Explicit, metadata-only discovery over existing research data inventories."""
import csv
import json
from datetime import datetime, timezone
from itertools import islice
from pathlib import Path


MATCH_STATES = ('EXACT_MATCH', 'PARTIAL_MATCH', 'HISTORICAL_QUALIFICATION_INSUFFICIENT',
                'MISSING_FIELDS', 'VERSION_INCOMPATIBLE', 'NO_MATCH', 'UNCONFIRMED')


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
               'version', 'historical_pit', 'license'}
    if not isinstance(requirement, dict) or set(requirement) - allowed:
        raise ValueError('Unsupported data requirement fields')
    for field in ('source', 'data_type', 'market', 'version', 'license'):
        if field in requirement and (not isinstance(requirement[field], str) or not requirement[field].strip()):
            raise ValueError(field + ' must be a nonempty string')
    for field in ('start', 'end'):
        if field in requirement:
            _instant(requirement[field])
    for field in ('fields', 'symbols'):
        if field in requirement and (not isinstance(requirement[field], list)
                or any(not isinstance(value, str) for value in requirement[field])):
            raise ValueError(field + ' must be a list of strings')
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

    for field, expected in requirement.items():
        actual = (asset.get('qualification', {}).get(field) if field == 'historical_pit'
                  else asset.get(field))
        if field == 'historical_pit':
            if type(expected) is not bool:
                raise ValueError('historical_pit must be boolean')
            if not expected:
                continue
            if actual is not True:
                issue(field, 'HISTORICAL_QUALIFICATION_INSUFFICIENT', expected, actual)
        elif actual is None or actual == 'UNKNOWN':
            issue(field, 'UNCONFIRMED', expected, actual)
        elif field in {'fields', 'symbols'}:
            if not isinstance(expected, list) or any(not isinstance(v, str) for v in expected):
                raise ValueError(field + ' must be a list of strings')
            missing = sorted(set(expected) - set(actual))
            if missing:
                issue(field, 'MISSING_FIELDS' if field == 'fields' else 'PARTIAL_MATCH', missing, actual)
        elif field in {'start', 'end'}:
            if (_instant(actual) > _instant(expected) if field == 'start'
                    else _instant(actual) < _instant(expected)):
                issue(field, 'PARTIAL_MATCH', expected, actual)
        elif actual != expected:
            issue(field, 'VERSION_INCOMPATIBLE' if field == 'version' else 'NO_MATCH', expected, actual)
    if requirement.get('start') is not None or requirement.get('end') is not None:
        gaps = asset.get('gaps')
        if gaps is None:
            issue('gaps', 'UNCONFIRMED', [], None)
        elif gaps:
            relevant = [gap for gap in gaps
                        if ('start' not in requirement or _instant(gap) >= _instant(requirement['start']))
                        and ('end' not in requirement or _instant(gap) <= _instant(requirement['end']))]
            if relevant:
                issue('gaps', 'PARTIAL_MATCH', [], relevant)
    priority = ('NO_MATCH', 'VERSION_INCOMPATIBLE', 'MISSING_FIELDS',
                'HISTORICAL_QUALIFICATION_INSUFFICIENT', 'UNCONFIRMED', 'PARTIAL_MATCH')
    states = {row['state'] for row in diagnostics}
    return dict(asset_id=asset['asset_id'], state=next((s for s in priority if s in states), 'EXACT_MATCH'),
                diagnostics=diagnostics, asset=asset,
                match_scope='DECLARED_METADATA_COMPATIBILITY_ONLY',
                accessibility=asset.get('accessibility', 'NOT_CHECKED'), usable=None)


def match_assets(assets, requirement):
    """Match an already bounded candidate page; never silently choose a source."""
    _validate_requirement(requirement)
    results = [match_asset(asset, requirement) for asset in assets]
    return dict(interface_version=1, state='NO_MATCH' if not results else 'CANDIDATES',
                candidates=results, requirement=requirement, automatic_selection=False)
