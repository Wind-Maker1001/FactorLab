"""Explicit bounded supply through existing research collectors and version publication."""
import json
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import pandas as pd

from factorlab.integrations.binance.market import (
    BAR_COLUMNS, FUNDING_COLUMNS, bars, funding, milliseconds, paginate, symbol_name, window,
)
from factorlab.research.data_versions import DataVersionStore
from factorlab.research.data_update import ReusingClient
from factorlab.research.receipt_clients import RecordingClient

STEP = 3_600_000
PROVIDER = 'BINANCE_USDM_PUBLIC_MAINNET'
SCHEMAS = {'bars_1h': BAR_COLUMNS, 'funding': FUNDING_COLUMNS}


def _subtract(start, end, coverage):
    ranges = [(start, end)]
    for lo, hi in coverage:
        ranges = [(a, b) for left, right in ranges for a, b in
                  [(left, min(right, lo)), (max(left, hi), right)] if a < b]
    return [list(pair) for pair in ranges]


def _latest(root):
    pointer = root / 'LATEST'
    return pointer.read_text().strip() if pointer.exists() else None


def plan_supply(*, root, requirements, source='BINANCE', version=None):
    """Plan exact exclusive windows without writing assets or initiating requests.

    Requirements are a mapping with symbols, start, end, datasets (or data_type),
    and optional fields. Funding coverage is successful request coverage, never
    a claim of regularly spaced observed events. Unknown qualification remains
    unknown; public endpoint selection does not certify research admission.
    """
    root = Path(root).resolve()
    requirements = json.loads(json.dumps(requirements))
    source = source.upper()
    if requirements.get('end_exclusive', True) is not True:
        raise ValueError('supply requires end_exclusive=true')
    start, end, _ = window(requirements['start'], requirements['end'], '1h')
    if end > pd.Timestamp.now(tz='UTC').floor('h').value // 1_000_000:
        raise ValueError('only completed hours may be supplied')
    symbols = requirements['symbols']
    if not isinstance(symbols, list) or not symbols or len(set(symbols)) != len(symbols):
        raise ValueError('symbols must be a nonempty unique list')
    kinds = requirements.get('datasets', [requirements.get('data_type', 'bars_1h')])
    if not isinstance(kinds, list) or not kinds or len(set(kinds)) != len(kinds):
        raise ValueError('datasets must be a nonempty unique list')
    latest = _latest(root)
    parent = version or latest
    manifest = DataVersionStore(root).manifest(parent) if parent else None
    blocked, actions, existing, gaps = [], [], [], []
    missing_fields = {}
    limitations = ['Historical PIT and licensing qualification are not certified by acquisition.',
                   'Provider responses contain the fixed endpoint field set, not a field projection.',
                   'Funding is an irregular event stream; request coverage is not observation completeness.']
    if source not in {'BINANCE', PROVIDER}:
        reason = {'ALPACA': 'Existing MarketCache/MarketDataService requires explicit cache and credential entitlement binding.',
                  'CSMAR': 'Existing catalog/native/prepare requires licensed local input selection; no public downloader.',
                  'SEC': 'Existing SEC accession artifact import requires explicit issuer and evidence selection.'}.get(
                      source, 'Existing source collector has not been capability-audited for exact supply request bounds.')
        blocked.append(dict(code='SOURCE_EXECUTION_UNAVAILABLE', source=source, reason=reason))
    if manifest and manifest['source_identity'].get('provider') != PROVIDER:
        blocked.append(dict(code='SOURCE_LINEAGE_MISMATCH'))
    supported_keys = {'symbols', 'start', 'end', 'datasets', 'data_type', 'fields', 'frequency', 'price_basis', 'end_exclusive'}
    for key in sorted(set(requirements) - supported_keys):
        blocked.append(dict(code='UNSUPPORTED_REQUIREMENT', requirement=key))
    if requirements.get('frequency', '1h') != '1h':
        blocked.append(dict(code='UNSUPPORTED_FREQUENCY'))
    if requirements.get('price_basis', 'RAW_USDT') != 'RAW_USDT':
        blocked.append(dict(code='UNSUPPORTED_PRICE_BASIS'))
    for symbol in symbols:
        if source in {'BINANCE', PROVIDER}:
            symbol_name(symbol)
        if manifest and symbol in manifest['symbols']:
            identity = manifest['symbols'][symbol].get('source_identity', manifest['source_identity'])
            if identity.get('provider') != PROVIDER:
                blocked.append(dict(code='SOURCE_LINEAGE_MISMATCH', symbol=symbol))
        for kind in kinds:
            if manifest and manifest.get('dataset_sources', {}).get(kind, {}).get('provider', PROVIDER) != PROVIDER:
                blocked.append(dict(code='SOURCE_LINEAGE_MISMATCH', dataset=kind))
            if kind not in SCHEMAS:
                blocked.append(dict(code='UNSUPPORTED_DATASET', dataset=kind))
                continue
            fields = requirements.get('fields', [])
            fields = fields.get(kind, []) if isinstance(fields, dict) else fields
            unknown = sorted(set(fields) - set(SCHEMAS[kind]))
            if unknown:
                missing_fields[kind] = unknown
                blocked.append(dict(code='UNSUPPORTED_FIELDS', dataset=kind, fields=unknown))
            key = f'{symbol}/{kind}'
            requested = manifest.get('request_coverage', {}).get(key, []) if manifest else []
            pieces = [p for k, p in (manifest or {}).get('partitions', {}).items() if k.startswith(key + '/')]
            for partition in pieces:
                if milliseconds(partition['last']) < start or milliseconds(partition['first']) >= end:
                    continue
                declared = partition.get('fields')
                absent = sorted(set(fields) - set(declared or []))
                if fields and declared is None:
                    blocked.append(dict(code='STORED_SCHEMA_UNCONFIRMED', symbol=symbol,
                                        dataset=kind, fields=fields))
                elif absent:
                    missing_fields.setdefault(key, []).extend(absent)
                    blocked.append(dict(code='STORED_FIELDS_MISSING', symbol=symbol,
                                        dataset=kind, fields=absent))
            remaining = _subtract(start, end, requested)
            observed_missing = None
            if kind == 'bars_1h':
                observed = [[milliseconds(p['first']), milliseconds(p['last']) + STEP] for p in pieces]
                observed_missing = _subtract(start, end, observed)
                for lo, hi in (manifest or {}).get('coverage', {}).get(symbol, {}).get('gap_ranges', []):
                    lo, hi = max(start, milliseconds(lo)), min(end, milliseconds(hi))
                    if lo < hi:
                        observed_missing.append([lo, hi])
                observed_complete = _subtract(start, end, observed_missing)
                remaining = _subtract(start, end, requested + observed_complete)
                # Successful empty or partial responses are not repeatedly downloaded.
                if observed_missing and not remaining:
                    blocked.append(dict(code='OBSERVATION_GAP_ALREADY_REQUESTED', symbol=symbol,
                                        dataset=kind, ranges=observed_missing))
            existing.append(dict(symbol=symbol, dataset=kind, request_coverage=requested,
                                 observed_partitions=len(pieces), observation_missing=observed_missing,
                                 observation_semantics='HOURLY_NO_FILL' if kind == 'bars_1h' else 'IRREGULAR_EVENTS'))
            gaps.append(dict(symbol=symbol, dataset=kind, request_missing=remaining,
                             observation_missing=observed_missing))
            for lo, hi in remaining:
                actions.append(dict(symbol=symbol, dataset=kind, start=lo, end=hi,
                                    endpoint='klines' if kind == 'bars_1h' else 'fundingRate',
                                    returned_fields=SCHEMAS[kind]))
    if blocked:
        actions = []
    result = dict(interface_version=1, interval_convention='START_INCLUSIVE_END_EXCLUSIVE',
                root=str(root), source=source, parent_version=parent,
                latest_version=latest, requirements=requirements, existing_coverage=existing,
                missing=gaps, missing_symbols=[s for s in symbols if s not in (manifest or {}).get('symbols', {})],
                missing_fields=missing_fields, actions=actions, blocked=blocked,
                no_op=not actions and not blocked, limitations=limitations,
                qualification=dict(historical_pit=None, license=None, formal_admission=False))
    result['plan_id'] = sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()
    return result


def execute_supply(plan, *, output, catalog=None, replay_only=False):
    """Execute the pinned plan, replaying successful receipts before public GETs.

    Output is an evidence directory; the immutable store remains the plan root.
    A catalog may implement refresh() to refresh its registered affected root.
    """
    fresh = plan_supply(root=plan['root'], requirements=plan['requirements'],
                        source=plan['source'], version=plan['parent_version'])
    if fresh != plan:
        raise ValueError('stale or modified supply plan; plan again')
    if plan['blocked']:
        raise ValueError('supply plan is blocked')
    result = dict(parent_version=plan['parent_version'], version_id=plan['parent_version'],
                  changed=False, no_op=plan['no_op'], receipts=[], actions=plan['actions'])
    if plan['no_op']:
        return result
    root = Path(plan['root'])
    output = Path(output).resolve()
    if output == root or root.is_relative_to(output):
        raise ValueError('output must be a separate evidence directory')
    output.mkdir(parents=True, exist_ok=False)
    store = DataVersionStore(root)
    parent = store.manifest(plan['parent_version']) if plan['parent_version'] else None
    receipts = root / 'receipts'
    receipts.mkdir(parents=True, exist_ok=True)
    client = ReusingClient(receipts, max_requests=100, max_seconds=300, replay_only=replay_only)
    source = output / ('normalized-' + uuid4().hex)
    source.mkdir()
    report = dict(symbols={}, datasets=sorted({a['dataset'] for a in plan['actions']}),
                  request_coverage={}, receipt_root=str(receipts),
                  historical_rules_verified=False, source=PROVIDER)
    for symbol in sorted({a['symbol'] for a in plan['actions']}):
        target = source / symbol
        target.mkdir()
        info = dict(errors=[], historical_rules_verified=False, fresh_independent_oos=False)
        report['symbols'][symbol] = info
        contract = (parent or {}).get('symbols', {}).get(symbol, {}).get('contract')
        if contract is not None:
            (target / 'current_rules.json').write_text(json.dumps(contract))
        for kind in report['datasets']:
            recording = RecordingClient(client)
            selected = [a for a in plan['actions'] if a['symbol'] == symbol and a['dataset'] == kind]
            frames = []
            for action in selected:
                lo, hi = action['start'], action['end']
                recording = RecordingClient(client)
                paginate(recording, action['endpoint'], symbol=symbol, start=lo, end=hi,
                         archive=receipts, interval='1h' if kind == 'bars_1h' else None)
                frames.append(bars(recording.rows, lo, hi, STEP, hi) if kind == 'bars_1h'
                              else funding(recording.rows, symbol, lo, hi))
                report['request_coverage'].setdefault(f'{symbol}/{kind}', []).append([lo, hi])
            frame = pd.concat(frames, ignore_index=True) if frames else (
                bars([], 0, STEP, STEP, STEP) if kind == 'bars_1h' else funding([], symbol, 0, STEP))
            frame.to_parquet(target / (kind + '.parquet'), index=False)
            info[kind] = dict(rows=len(frame), requested_ranges=[[a['start'], a['end']] for a in selected])
    (source / 'qualification_manifest.json').write_text(json.dumps(report))
    if _latest(root) != plan['latest_version']:
        raise ValueError('store changed during acquisition; plan again before publishing')
    published = store.update(source, parent=plan['parent_version'], expected_latest=plan['latest_version'])
    result.update(version_id=published['version_id'], changed=published['version_id'] != plan['parent_version'],
                  no_op=False, receipts=[dict(receipt_id=key, **binding) for key, binding in published['raw_bindings'].items()
                      if binding.get('kind') == 'receipt' and key not in (parent or {}).get('raw_bindings', {})], receipt_root=str(receipts),
                  actual_coverage=published.get('coverage', {}), request_coverage=published.get('request_coverage', {}))
    (output / 'supply_result.json').write_text(json.dumps(result, indent=2))
    if catalog is not None and result['changed']:
        for registered in catalog.roots():
            if registered['kind'] == 'version_store' and Path(registered['path']).resolve() == root:
                catalog.refresh(registered['root_id'])
    return result
