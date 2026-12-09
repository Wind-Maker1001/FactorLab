"""Bounded evidence inspection without financial qualification or source fusion."""
from collections import Counter
from decimal import Decimal
from io import BytesIO
import json
import hashlib
import math
import re
from pathlib import Path
import zipfile

import pandas as pd

from factorlab.data.evidence import sha256
from factorlab.data.research_input import SAFETY
from factorlab.errors import SchemaError

KEYS = ['date', 'symbol']



OUTCOMES = ['MATCHED', 'MISMATCH', 'SOURCE_MISSING', 'SEMANTICALLY_INCOMPARABLE', 'INSUFFICIENT_EVIDENCE']



MATRIX_FIELDS = ['object', 'category', 'source', 'dataset', 'symbol', 'security_id',
                 'observation_window', 'field', 'native_field', 'unit', 'availability',
                 'source_manifest', 'file_sha256', 'raw_or_adjusted', 'status_semantics',
                 'known_at_evidence', 'revision_evidence', 'coverage_status', 'limitation']



def pinned(path, expected):
    payload = Path(path).read_bytes()
    if sha256(payload) != expected:
        raise SchemaError('input identity drift')
    return payload



def pinned_repository_text(path, expected_lf_sha256):
    """Bind tracked text independently of Git's checkout EOL conversion."""
    payload = Path(path).read_bytes()
    text = payload.replace(b'\r\n', b'\n')
    if sha256(text) != expected_lf_sha256:
        raise SchemaError('repository text identity drift')
    return text



def unique(frame):
    if frame.duplicated(KEYS).any() or frame[KEYS].isna().any().any():
        raise SchemaError('invalid or duplicate observation keys')



def compare(left, right, field, left_semantics, right_semantics):
    """Compare only explicitly equal units, price basis and field meaning."""
    unique(left)
    unique(right)
    result = dict.fromkeys(OUTCOMES, 0)
    joined = left[KEYS].merge(right[KEYS], on=KEYS, how='outer', indicator=True)
    result['SOURCE_MISSING'] = int(joined['_merge'].ne('both').sum())
    overlap = int(joined['_merge'].eq('both').sum())
    if field not in left or field not in right:
        result['INSUFFICIENT_EVIDENCE'] = overlap
    elif any(left_semantics.get(k) is None or right_semantics.get(k) is None
             for k in ('unit', 'basis', 'meaning')):
        result['SEMANTICALLY_INCOMPARABLE'] = overlap
    elif left_semantics != right_semantics:
        result['SEMANTICALLY_INCOMPARABLE'] = overlap
    else:
        values = left[KEYS + [field]].merge(right[KEYS + [field]], on=KEYS, validate='one_to_one')
        missing = values[field + '_x'].isna() | values[field + '_y'].isna()
        equal = values[field + '_x'].eq(values[field + '_y'])
        result['INSUFFICIENT_EVIDENCE'] = int(missing.sum())
        result['MATCHED'] = int((~missing & equal).sum())
        result['MISMATCH'] = int((~missing & ~equal).sum())
    return result



def status_association(raw, state):
    """Associate observed codes and nulls without certifying their causal meaning."""
    if 'suspended' not in state:
        return dict(status='UNKNOWN', reason='suspended field unavailable')
    merged = raw.merge(state[KEYS + ['suspended']], on=KEYS, how='inner', validate='one_to_one')
    suspended = merged.suspended.eq(1)
    missing = merged[['raw_open', 'raw_high', 'raw_low', 'raw_close']].isna().any(axis=1)
    return dict(overlap=len(merged), vendor_suspended_code_1=int(suspended.sum()),
                code_1_and_missing_raw_ohlc=int((suspended & missing).sum()),
                code_1_and_csmar_nontrading_proxy=int((suspended & merged.trade_status.eq(0)).sum()),
                missing_raw_ohlc_and_code_not_1=int((missing & ~suspended).sum()),
                meaning='OBSERVATIONAL_ASSOCIATION_ONLY; HISTORICAL_STATUS_CERTIFICATION_UNKNOWN')



def event_versions(events):
    """Describe observed duplicates/revisions, never infer a complete revision chain."""
    keys = [(e['event_id'], e.get('revision')) for e in events]
    return dict(duplicate_versions=sum(n - 1 for n in Counter(keys).values() if n > 1),
                multiple_versions=sum(len({e.get('revision') for e in events if e['event_id'] == key}) > 1
                                      for key in {e['event_id'] for e in events}),
                revision_chain='UNKNOWN')



def return_status(receipt, evidence):
    """Reconcile pinned saved holdings and accounting without recomputing a strategy."""
    if receipt['comparison_manifest_sha256'] != evidence['comparison_manifest_sha256']:
        raise SchemaError('wrong saved return source combination')
    versions = event_versions(evidence['events'])
    if versions['duplicate_versions'] or versions['multiple_versions']:
        raise SchemaError('ambiguous bounded event versions')
    results = {}
    for strategy, saved in receipt['strategies'].items():
        actual = {e['event_id']: e for e in saved['events']}
        if len(actual) != len(saved['events']) or set(actual) != {e['event_id'] for e in evidence['events']}:
            raise SchemaError('bounded event source mismatch')
        total = Decimal(0)
        for event in evidence['events']:
            held = actual[event['event_id']]
            if any(held[k] != event[k] for k in ('record_date', 'ex_date', 'scheduled_pay_date', 'cash_per_share')):
                raise SchemaError('bounded event terms mismatch')
            amount = Decimal(str(held['eligible_shares'])) * Decimal(event['cash_per_share'])
            if amount != Decimal(held['gross_entitlement']):
                raise SchemaError('saved entitlement mismatch')
            total += amount
        if total != Decimal(saved['bounded_gross_entitlement']):
            raise SchemaError('saved bounded total mismatch')
        results[strategy] = dict(
            raw_price_return_net_trading_costs=saved['raw_price_return_net_costs'],
            same_execution_path_explicit_costs=saved['trading_costs'],
            same_execution_path_price_pnl_before_explicit_costs=saved['raw_price_pnl_before_explicit_costs'],
            cost_return_effect=saved['trading_cost_return_effect'],
            bounded_gross_dividend_entitlement=str(total), record_close_holdings=saved['events'],
            actual_received_cash=None, tax_amount=None, annual_pretax_total_return=None,
            annual_aftertax_total_return=None)
    return dict(definition='RAW_PRICE_RETURN_NET_OF_TRADING_COSTS; NOT_TOTAL_RETURN',
                accounting_source='PINNED_SAVED_RECEIPT',
                coverage_status=evidence['coverage_status'], known_at_evidence='UNKNOWN',
                revision_evidence='UNKNOWN', account_tax_contract='UNKNOWN',
                account_receipt_contract='UNKNOWN', blockers=evidence['blockers'], strategies=results)



def archive_table(path, table, spec, symbols, start, end):
    """Project only pinned members; bind payload, receipt, schema and table identity."""
    pieces, bindings, missing_fields = [], [], set()
    with zipfile.ZipFile(path) as archive:
        schema = archive.read(table + '/schema.json')
        if sha256(schema) != spec['schema_sha256']:
            raise SchemaError('archive schema identity drift')
        for member in spec['members']:
            name = member['member']
            if not name.startswith(table + '/') or not name.endswith('.parquet') or '..' in Path(name).parts:
                raise SchemaError('wrong source table combination')
            lo, hi = Path(name).stem.split('_')
            if lo > end or hi < start:
                continue
            receipt_bytes = archive.read(name + '.receipt.json')
            if sha256(receipt_bytes) != member['receipt_sha256']:
                raise SchemaError('archive receipt identity drift')
            receipt = json.loads(receipt_bytes)
            if (receipt['table'] != table.split('/')[-1] or receipt['category'] != table.split('/')[0]
                    or receipt['sha256'] != member['sha256']):
                raise SchemaError('wrong source receipt combination')
            payload = archive.read(name)
            if sha256(payload) != member['sha256']:
                raise SchemaError('archive payload identity drift')
            # pandas projects available fields after the schema is read, so missing fields remain reportable.
            import pyarrow.parquet as pq
            schema_names = pq.read_schema(BytesIO(payload)).names
            required_keys = ['date', 'instrument'] if symbols is not None else ['date', 'market_code']
            if not set(required_keys).issubset(schema_names):
                raise SchemaError('source key fields missing')
            missing_fields.update(set(spec['columns']) - set(schema_names))
            columns = [c for c in spec['columns'] if c in schema_names]
            frame = pd.read_parquet(BytesIO(payload), columns=columns)
            frame['date'] = pd.to_datetime(frame.date)
            frame = frame.loc[frame.date.between(start, end)]
            if symbols is not None:
                frame = frame.loc[frame.instrument.isin(symbols)].rename(columns={'instrument': 'symbol'})
            else:
                frame = frame.loc[frame.market_code.eq('CN')]
            pieces.append(frame)
            bindings.append(dict(member=name, sha256=member['sha256'], receipt_sha256=member['receipt_sha256'],
                                 exported_at_utc=receipt['exported_at_utc']))
    frame = pd.concat(pieces, ignore_index=True) if pieces else pd.DataFrame(columns=spec['columns'])
    if symbols is not None:
        frame = frame.rename(columns={'instrument': 'symbol'})
    if symbols is not None and len(frame):
        unique(frame)
    elif symbols is None and frame.date.duplicated().any():
        raise SchemaError('duplicate supplier calendar dates')
    return frame, dict(schema_sha256=spec['schema_sha256'], members=bindings,
                       missing_fields=sorted(missing_fields), historical_known_at=None, revision_chain=None)



def capability(raw_ready, identity_bound, event_terms=False):
    """Task-specific conjunction, not a score or a financial admission grant."""
    level = 0 if not identity_bound else (3 if raw_ready and event_terms else (2 if raw_ready else 1))
    return dict(level=level, formal_admission=False, historical_pit=False, hfq_verified=False,
                level4='NOT_GRANTED_BY_THIS_TOOL', safety=SAFETY)



def write_outputs(report, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    summary = {k: v for k, v in report.items() if k not in ('coverage', 'comparisons', 'returns', 'inputs')}
    summary['artifacts'] = dict(coverage='coverage.csv', comparisons='comparisons.csv',
                               returns='return-status.json', inputs='input-identities.json', capabilities='capabilities.csv')
    for name, value in [('summary.json', summary), ('return-status.json', report['returns']),
                        ('input-identities.json', report['inputs'])]:
        (output / name).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    pd.DataFrame(report['coverage'], columns=MATRIX_FIELDS).to_csv(output / 'coverage.csv', index=False)
    pd.DataFrame(report['comparisons']).to_csv(output / 'comparisons.csv', index=False)
    pd.DataFrame([dict(object=o, symbol=s, **{k: v for k, v in c.items() if k != 'safety'})
                  for o, obj in report['objects'].items() for s, c in obj['capabilities'].items()]).to_csv(
                      output / 'capabilities.csv', index=False)


def binary64(text):
    match = re.fullmatch(r'np\.float64\(([-+0-9.eE]+)\)', text)
    if match is None:
        raise ValueError('unsupported saved numeric representation')
    return float(match[1])



def analyze_precision(raw, *, source_versions, dates):
    data = json.loads(raw)
    if data['source_versions'] != source_versions:
        raise ValueError('private sample source version mismatch')
    differences = data['differences']
    native = {row['date']: row['native_Dnvaltrd'] for row in data['native_amounts']}
    if tuple(row['date'] for row in differences) != dates or set(native) != set(dates):
        raise ValueError('sample dates differ from declared scope')
    rows = []
    for row in differences:
        cs, bq = binary64(row['csmar']), binary64(row['bigquant'])
        decimal = Decimal(native[row['date']])
        delta = Decimal.from_float(bq) - Decimal.from_float(cs)
        if delta != Decimal(row['bigquant_minus_csmar_exact']):
            raise ValueError('saved delta inconsistent with binary64 inputs')
        rows.append({
            'date': row['date'],
            'native_input_sha256': hashlib.sha256(native[row['date']].encode()).hexdigest(),
            'native_decimal_exactly_representable_binary64': Decimal.from_float(float(decimal)) == decimal,
            'native_to_prepared_equal': float(decimal) == cs,
            'exact_equal': cs == bq,
            'bigquant_minus_csmar_exact': str(delta),
            'signed_ulps': float(delta / Decimal.from_float(math.ulp(cs))),
            'adjacent_binary64': math.nextafter(cs, bq) == bq,
            'candidate_decimal_places_equal': {
                str(p): Decimal.from_float(cs).quantize(Decimal(1).scaleb(-p)) ==
                        Decimal.from_float(bq).quantize(Decimal(1).scaleb(-p))
                for p in (0, 2, 4, 6, 8)
            },
        })
    return {
        'schema': 'BOUNDED_PRECISION_EXPERIMENT_V1',
        'input_sha256': hashlib.sha256(raw).hexdigest(),
        'source_versions': source_versions,
        'evidence_status': 'PREVIOUS_EVIDENCE_REUSED',
        'observations': rows,
        'economic_unit_bigquant': 'UNKNOWN',
        'bigquant_original_decimal_input': 'UNKNOWN',
        'supplier_algorithm': 'UNRESOLVED',
        'historical_known_at': 'UNKNOWN',
        'exact_cross_source_status': 'FAIL',
        'candidate_rule_certified': False,
        'note': 'Rounding agreement is a candidate experiment, not a field or precision contract.',
    }

