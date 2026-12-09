"""Bounded evidence inspection without financial qualification or source fusion."""
from collections import Counter
from decimal import Decimal
from io import BytesIO
import json
import io
import numpy as np
from factorlab.dataset.identity import json_hash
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



def sorted_workbook_rows(path, *, member, first_row, width, date_column, keys):
    """Read a declared code-sorted prefix and retain only exact caller-owned keys."""
    from openpyxl import load_workbook
    codes = {code for code, _ in keys}
    with zipfile.ZipFile(path) as archive:
        content = archive.read(member)
    workbook = load_workbook(BytesIO(content), read_only=True, data_only=True)
    try:
        selected, scanned = [], 0
        for row in workbook.active.iter_rows(min_row=first_row, max_col=width, values_only=True):
            scanned += 1
            code = str(row[0]).zfill(6)
            if code > max(codes):
                break
            day = str(row[date_column])[:10]
            if (code, day) in keys:
                selected.append((day, row))
        return dict(member=member, sha256=sha256(content), scanned_prefix_rows=scanned,
                    target_rows=len(selected), rows=selected)
    finally:
        workbook.close()


PRICES = ["raw_open", "raw_high", "raw_low", "raw_close"]
RISK_COLUMNS = KEYS + ['issue_type', 'source', 'source_field', 'raw_value',
    'research_impact', 'evidence_available', 'sidecar_coverage', 'recommended_action',
    'verification_status', 'knowledge_class', 'fold', 'member', 'holding_exposure']

def digest(raw):
    return hashlib.sha256(raw).hexdigest()



def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False,
                              default=str) + '\n', encoding='utf-8')



def checked(raw, expected):
    if digest(raw) != expected:
        raise ValueError('INPUT_HASH_DRIFT')
    return raw



def validate_symbols(symbols):
    if len(symbols) != len(set(symbols)) or any(
            re.fullmatch(r'(?:[03]\d{5}\.SZ|6\d{5}\.SH)', s) is None for s in symbols):
        raise ValueError('ILLEGAL_SECURITY_IDENTITY')



def frozen_inputs(config, *, repository):
    loaded = {}
    for name, pin in config['inputs'].items():
        raw = (repository / pin['path']).read_bytes().replace(b'\r\n', b'\n')
        loaded[name] = json.loads(checked(raw, pin['lf_sha256']))
    manifest, freeze = loaded['manifest'], loaded['freeze']
    if json_hash(manifest['entries']) != manifest['identity'] or manifest['identity'] != freeze['data_identity']:
        raise ValueError('FROZEN_DATA_IDENTITY_DRIFT')
    validate_symbols(manifest['symbols'])
    if json_hash(loaded['study']) != freeze['config_hash']:
        raise ValueError('FROZEN_STUDY_CONFIG_DRIFT')
    return loaded



def make_panel(bars, status, members, scan, symbols):
    validate_symbols(symbols)
    grid = pd.MultiIndex.from_product([scan, symbols], names=KEYS).to_frame(index=False)
    duplicates = []
    for source, frame in [('PRICE', bars), ('STATE', status)]:
        duplicates.extend(dict(date=r['date'], symbol=r['symbol'], source=source, count=int(r['count']))
            for r in frame.groupby(KEYS).size().rename('count').reset_index().query('count > 1').to_dict('records'))
    # Ambiguous rows are diagnosed, not silently resolved to a chosen vendor row.
    price = bars.loc[~bars.duplicated(KEYS, keep=False)].rename(columns={'source_sha256': 'price_sha', 'source_member': 'price_member'})
    state = status.loc[~status.duplicated(KEYS, keep=False)].rename(columns={'source_sha256': 'state_sha', 'source_member': 'state_member'})
    panel = grid.merge(price.assign(price_key=True), on=KEYS, how='left', validate='one_to_one')
    panel = panel.merge(state.assign(state_key=True), on=KEYS, how='left', validate='one_to_one')
    panel = panel.merge(members.assign(member=True), on=KEYS, how='left', validate='one_to_one')
    panel['member'] = panel.member.eq(True)
    panel = panel.sort_values(['symbol', 'date']).reset_index(drop=True)
    numeric = panel[PRICES + ['volume']].to_numpy(dtype=float)
    finite = np.isfinite(numeric)
    ohlc = (panel.raw_low.le(panel[['raw_open', 'raw_close']].min(axis=1))
        & panel.raw_high.ge(panel[['raw_open', 'raw_close']].max(axis=1))
        & panel.raw_low.le(panel.raw_high) & panel[PRICES].gt(0).all(axis=1))
    panel['valid_ohlc'] = finite[:, :4].all(axis=1) & ohlc
    panel['observed_close'] = (np.isfinite(panel.raw_close) & panel.raw_close.gt(0)
        & panel.valid_ohlc & panel.volume.gt(0) & np.isfinite(panel.volume) & ~panel.suspended.eq(1))
    panel['observed_valid'] = panel.valid_ohlc & finite.all(axis=1) & panel.volume.gt(0) & panel.suspended.eq(0)
    panel['suspension_proxy'] = panel.suspended.eq(1) | (panel.volume.eq(0) & ~panel.observed_close)
    panel['previous_close'] = panel.raw_close.where(panel.observed_close).groupby(panel.symbol).transform(lambda s: s.ffill().shift())
    panel['previous_date'] = panel.date.where(panel.observed_close).groupby(panel.symbol).transform(lambda s: s.ffill().shift())
    panel['next_date'] = panel.date.where(panel.observed_close).groupby(panel.symbol).transform(lambda s: s.bfill().shift(-1))
    panel['next_close'] = panel.raw_close.where(panel.observed_close).groupby(panel.symbol).transform(lambda s: s.bfill().shift(-1))
    return panel, duplicates



def diagnose(panel, test, folds, duplicates, evidence=None):
    local = panel.loc[panel.date.isin(test)].copy()
    local['fold'] = local.date.map(folds)
    facts = {} if evidence is None else {(f.security, f.day, f.field): f for f in evidence.facts}
    coverage = []
    for (symbol, day, field), fact in sorted(facts.items()):
        coverage.append(dict(date=day, symbol=symbol, field=field,
            evidence_class=fact.evidence_class, verification_status=fact.verification_status,
            knowledge_class=fact.known_at_status, coverage='EXACT_VALIDATED_CANDIDATE',
            trading_permission=False, policy_approved_for_frozen_execution=False))
    risks = []
    def add(mask, issue, field, impact, action, verification='SOURCE_OBSERVED', source='BIGQUANT'):
        for row in local.loc[mask].itertuples():
            fields = [f for s, d, f in facts if s == row.symbol and d == str(row.date.date())]
            value = getattr(row, field, None)
            risks.append(dict(date=str(row.date.date()), symbol=row.symbol, issue_type=issue,
                source=source, source_field=field,
                raw_value='null' if value is None or pd.isna(value) else str(value),
                research_impact=impact, evidence_available=';'.join(fields) or 'NONE',
                sidecar_coverage='EXACT_VALIDATED_CANDIDATE' if fields else 'NONE',
                recommended_action=action, verification_status=verification,
                knowledge_class='EX_POST_DATA_DIAGNOSTIC', fold=int(row.fold), member=bool(row.member),
                holding_exposure='HOLDING_EXPOSURE_NOT_ASSESSED'))
    add(~local.price_key.eq(True), 'MISSING_PRICE', 'price_key', 'MISSING_BAR', 'Locate source bar; never synthesize an execution price')
    for field, impact in [('raw_open', 'MISSING_OPEN'), ('raw_close', 'MISSING_CLOSE')]:
        add(local.price_key.eq(True) & local[field].isna(), 'MISSING_PRICE', field, impact, 'Separate missing observation from a suspension valuation assumption')
    values = local[PRICES + ['volume']].to_numpy(dtype=float)
    for field in PRICES + ['volume']:
        add(local.price_key.eq(True) & ~np.isfinite(local[field]), 'MISSING_PRICE', field,
            'NONFINITE_VALUE', 'Inspect field coverage; missing and zero are distinct')
    add(local.price_key.eq(True) & np.isfinite(values[:, :4]).all(axis=1) & ~local.valid_ohlc,
        'MISSING_PRICE', 'raw_close', 'INVALID_OHLC', 'Verify raw-price semantics without automatic correction')
    add(local.volume.lt(0), 'MISSING_PRICE', 'volume', 'INVALID_VOLUME', 'Verify source volume')
    add(local.suspended.eq(1), 'KNOWN_NONTRADABLE', 'suspended', 'SUPPLIER_SUSPENSION_NOT_EXECUTION_PRICE', 'Retain nontradable status; confirm evidence for valuation')
    for field in ['suspended', 'st_status']:
        add(local[field].isna(), 'MISSING_STATE', field, 'SOURCE_STATE_MISSING', 'Obtain state evidence; do not default to normal')
        add(local[field].notna() & ~local[field].isin([0, 1]), 'UNSUPPORTED_STATUS_ENUM', field,
            'SOURCE_PRESENT_ADAPTER_DISCARDS_SEMANTICS_UNVERIFIED', 'Keep raw enum; require versioned semantics or exact sidecar')
    add(local.is_risk_warning.notna() & ~local.is_risk_warning.isin([0, 1]),
        'UNSUPPORTED_STATUS_ENUM', 'is_risk_warning', 'READABLE_ECONOMIC_SEMANTICS_UNKNOWN', 'Verify vendor dictionary')
    add(local.is_risk_warning.isna(), 'MISSING_STATE', 'is_risk_warning', 'SOURCE_OPTIONAL_STATE_MISSING', 'Preserve missingness')
    add(local.is_risk_warning.eq(1), 'MISSING_STATE', 'is_risk_warning', 'SOURCE_PRESENT_ADAPTER_NOT_CONSUMED', 'Document field contract; do not infer generic ST mapping')
    add(~local.observed_close, 'VALUATION_POLICY_REQUIRED', 'raw_close', 'NO_VERIFIED_REAL_CLOSE', 'Use independent evidence and an explicitly selected policy only for held shares')
    add(local.previous_close.isna(), 'MISSING_PRICE', 'previous_close', 'NO_PREVIOUS_REAL_CLOSE_WITHIN_BOUNDED_SCAN', 'Extend only the affected security observation boundary if needed')
    for field in ['pre_close', 'upper_limit', 'lower_limit']:
        add(local[field].isna() | ~np.isfinite(local[field]) | local[field].le(0),
            'MISSING_PRICE', field, 'PRICE_LIMIT_INPUT_UNAVAILABLE', 'Verify source/rule inputs; no execution permission')
    add(local.pre_close.gt(0) & local.previous_close.gt(0) &
        (local.pre_close / local.previous_close - 1).abs().gt(.001),
        'CORPORATE_ACTION_CANDIDATE', 'pre_close', 'PRE_CLOSE_DIFFERS_FROM_LAST_REAL_CLOSE', 'Review ex-rights or source basis; do not adjust prices')
    add(local.observed_close & local.previous_close.gt(0) &
        (local.raw_close / local.previous_close - 1).abs().gt(.2),
        'CORPORATE_ACTION_CANDIDATE', 'raw_close', 'ABS_RAW_CLOSE_JUMP_GT_20_PERCENT', 'Review action/resumption candidate, not a stock filter')
    add(local.exdr.notna() & local.exdr.ne(0), 'CORPORATE_ACTION_CANDIDATE', 'exdr',
        'SUPPLIER_EXDR_CANDIDATE_SEMANTICS_UNVERIFIED', 'Review supplier action flag')
    prior_member = panel.groupby('symbol').member.shift()
    exits = panel.loc[prior_member.eq(True) & ~panel.member & panel.date.isin(test), KEYS]
    exit_keys = pd.MultiIndex.from_frame(exits)
    add(pd.MultiIndex.from_frame(local[KEYS]).isin(exit_keys), 'PIT_UNVERIFIED', 'member',
        'HISTORICAL_MEMBER_EXIT_NOT_DELISTING_PROOF', 'Keep held securities observable after membership exit')
    for row in duplicates:
        if row['date'] in test:
            risks.append(dict(date=str(row['date'].date()), symbol=row['symbol'], issue_type='SOURCE_IDENTITY_CONFLICT',
                source='BIGQUANT_' + row['source'], source_field='date,symbol', raw_value=str(row['count']),
                research_impact='DUPLICATE_KEY', evidence_available='NONE', sidecar_coverage='NONE',
                recommended_action='Resolve duplicate identity; never choose latest silently', verification_status='SOURCE_OBSERVED',
                knowledge_class='EX_POST_DATA_DIAGNOSTIC', fold=folds[row['date']], member=False,
                holding_exposure='HOLDING_EXPOSURE_NOT_ASSESSED'))
    risk = pd.DataFrame(risks, columns=RISK_COLUMNS)
    gaps, intervals = [], []
    for symbol, part in local.groupby('symbol', sort=True):
        # Runs are measured on the full Test calendar, not only surviving members.
        for _, run in part.groupby(part.observed_close.ne(part.observed_close.shift()).cumsum()):
            first, last = run.iloc[0], run.iloc[-1]
            interval = dict(symbol=symbol, start=str(first.date.date()), end=str(last.date.date()),
                sessions=len(run), status='OBSERVED_RAW_CLOSE' if first.observed_close else 'NO_VERIFIED_REAL_CLOSE')
            intervals.append(interval)
            if first.observed_close:
                continue
            covered = sum((symbol, str(d.date()), 'valuation_mark') in facts for d in run.date)
            gaps.append(dict(**interval, last_real_close_date=None if pd.isna(first.previous_date) else str(first.previous_date.date()),
                last_real_close=None if pd.isna(first.previous_close) else float(first.previous_close),
                next_real_close_date=None if pd.isna(last.next_date) else str(last.next_date.date()),
                next_real_close=None if pd.isna(last.next_close) else float(last.next_close),
                suspension_candidate_sessions=int(run.suspension_proxy.sum()),
                supplier_confirmed_suspended_sessions=int(run.suspended.eq(1).sum()),
                sidecar_covered_sessions=covered, policy_candidate='EXACT_EVIDENCE_CARRY' if covered else 'NONE',
                approved_for_frozen_execution=False, holding_exposure='HOLDING_EXPOSURE_NOT_ASSESSED',
                terminal_missing_candidate=bool(last.date == test[-1]), delisting_status='UNKNOWN'))
    enums = []
    for field in ['suspended', 'st_status', 'is_risk_warning', 'price_limit_status', 'exdr']:
        for value, part in local.groupby(field, dropna=False):
            known = field in ('suspended', 'st_status') and pd.notna(value) and value in (0, 1)
            enums.append(dict(source='BIGQUANT', field=field, raw_value='null' if pd.isna(value) else str(value),
                sessions=len(part), securities=int(part.symbol.nunique()),
                classification='SOURCE_MISSING' if pd.isna(value) else 'ADAPTER_SUPPORTED' if known else
                    'ADAPTER_DISCARDS_SEMANTICS_UNVERIFIED' if field in ('suspended', 'st_status') else 'READABLE_NOT_CONSUMED_SEMANTICS_UNVERIFIED',
                first_date=str(part.date.min().date()), last_date=str(part.date.max().date())))
    return local, risk, pd.DataFrame(gaps), pd.DataFrame(enums), pd.DataFrame(coverage), intervals



def holding_exposure(args, loaded, local, risk, gaps, *, accounts):
    if args.study is None:
        return {'status': 'HOLDING_EXPOSURE_NOT_ASSESSED', 'accounts': []}
    pins = loaded['p9_result']['private_artifact_sha256']
    account_names = accounts
    accounts, affected = [], []
    held_keys, observed_keys = set(), set()
    for account in account_names:
        name = account + '/positions.parquet'
        raw = checked((args.study / name).read_bytes(), pins[name])
        positions = pd.read_parquet(io.BytesIO(raw), columns=KEYS + ['shares'])
        if positions.duplicated(KEYS).any():
            raise ValueError('DUPLICATE_SAVED_POSITION_KEY')
        validate_symbols(sorted(positions.symbol.unique()))
        if not positions.symbol.isin(local.symbol.unique()).all():
            raise ValueError('SAVED_POSITION_OUTSIDE_COHORT')
        joined = positions.merge(local[KEYS + ['observed_close']], on=KEYS, how='left', validate='one_to_one')
        bad = joined.shares.gt(0) & joined.observed_close.eq(False)
        affected.extend(dict(account=account, date=str(r.date.date()), symbol=r.symbol) for r in joined.loc[bad].itertuples())
        held_keys.update((str(r.date.date()), r.symbol) for r in positions.loc[positions.shares.gt(0)].itertuples())
        nav_name = account + '/nav.parquet'
        nav_raw = checked((args.study / nav_name).read_bytes(), pins[nav_name])
        nav = pd.read_parquet(io.BytesIO(nav_raw), columns=['date'])
        if nav.date.duplicated().any() or not positions.date.isin(nav.date).all():
            raise ValueError('SAVED_ACCOUNT_DATE_IDENTITY_CONFLICT')
        account_dates = pd.DatetimeIndex(nav.date)
        # NAV proves returned account dates, including sessions with no positions.
        observed_keys.update((str(d.date()), s) for d in account_dates for s in local.symbol.unique())
        accounts.append(dict(account=account, sha256=digest(raw), nav_sha256=digest(nav_raw),
            first_date=str(nav.date.min().date()), last_date=str(nav.date.max().date()),
            affected_held_security_days=int(bad.sum())))
    risk['holding_exposure'] = ['HELD_IN_SAVED_ACCOUNT' if (d, s) in held_keys else
        'NOT_HELD_IN_ASSESSED_ACCOUNTS' if (d, s) in observed_keys else 'HOLDING_EXPOSURE_NOT_ASSESSED'
        for d, s in zip(risk.date, risk.symbol)]
    for index, row in gaps.iterrows():
        keys = {(str(d.date()), row.symbol) for d in pd.DatetimeIndex(local.loc[
            local.symbol.eq(row.symbol) & local.date.between(row.start, row.end), 'date'])}
        gaps.loc[index, 'holding_exposure'] = ('HELD_IN_SAVED_ACCOUNT' if keys & held_keys else
            'NOT_HELD_IN_ASSESSED_ACCOUNTS' if keys <= observed_keys else 'HOLDING_EXPOSURE_NOT_ASSESSED')
    return dict(status='SAVED_LEDGER_PARTIAL_ACCOUNT_COVERAGE', accounts=accounts,
        affected_held_security_days=affected,
        interrupted_account=dict(account=loaded['p9_result']['interrupted_account'],
            reason=loaded['p9_result']['reason'], exposure='NO_RETURNED_LEDGER; DO_NOT_INFER_HOLDINGS'),
        other_accounts='HOLDING_EXPOSURE_NOT_ASSESSED')



def public_summary(local, risk, gaps, enums, coverage, exposure, entries, intervals, test, symbols):
    by_symbol = []
    for symbol, part in local.groupby('symbol', sort=True):
        own = risk.loc[risk.symbol.eq(symbol)]
        by_symbol.append(dict(symbol=symbol, test_sessions=len(part), member_sessions=int(part.member.sum()),
            price_keys=int(part.price_key.eq(True).sum()), state_keys=int(part.state_key.eq(True).sum()),
            observed_real_closes=int(part.observed_close.sum()), missing_real_closes=int((~part.observed_close).sum()),
            supplier_suspended=int(part.suspended.eq(1).sum()),
            unsupported_status_sessions=int((part.st_status.notna() & ~part.st_status.isin([0, 1])).sum()),
            issues={str(k): int(v) for k, v in own.issue_type.value_counts().items()}))
    ready = (local.observed_valid & local.st_status.isin([0, 1])
        & local.previous_close.gt(0))
    return dict(schema='EXECUTION_PREFLIGHT_V1', status='PREFLIGHT_COMPLETED',
        execution_input_classes=dict(EXECUTION_INPUT_READY=int(ready.sum()),
            KNOWN_NONTRADABLE=int(local.suspended.eq(1).sum())),
        execution_input_ready_meaning='PRICE_AND_CURRENT_ADAPTER_FIELDS_ONLY; NOT_PIT_OR_ORDER_PERMISSION',
        missing_real_closes_in_members=int((~local.observed_close & local.member).sum()),
        missing_bar_in_members=int((~local.price_key.eq(True) & local.member).sum()),
        unsupported_status_in_members=int((local.st_status.notna() & ~local.st_status.isin([0, 1]) & local.member).sum()),
        safety=list(SAFETY), formal_admission=False, live_money=False, execution_ready_certification=False,
        knowledge_class='EX_POST_DATA_DIAGNOSTIC', consumption=['BLOCKING_WARNING', 'VALUATION_EVIDENCE_INDEX'],
        selection_filter_permitted=False, signal_time_information='ONLY_SEPARATELY_VERIFIED_HISTORICAL_CONTRACTS',
        test=dict(first=str(test[0].date()), last=str(test[-1].date()), sessions=len(test), securities=len(symbols),
            grid_rows=len(local), folds={str(k): int(v) for k, v in local.groupby('fold').date.nunique().items()}),
        issues={str(k): int(v) for k, v in risk.issue_type.value_counts().items()},
        observation_classes={str(k): int(v) for k,v in risk.research_impact.value_counts().items()},
        observed_valid_sessions=int(local.observed_valid.sum()), missing_real_close_sessions=int((~local.observed_close).sum()),
        valuation_gap_runs=len(gaps), sidecar_candidates=len(coverage), holdings=exposure, securities=by_symbol,
        source_shards=entries, source_identity='FROZEN_SHARD_BYTES_AND_RECEIPTS_VERIFIED',
        stable_entity_identity='UNKNOWN', code_changes='UNKNOWN', delisting_confirmation='UNKNOWN',
        calendar='BIGQUANT_CN_SOURCE_CALENDAR_NOT_INDEPENDENT_EXCHANGE_CERTIFICATION',
        pit='UNVERIFIED_CURRENT_EXPORT_NOT_HISTORICAL_DELIVERY', hfq='UNVERIFIED_RAW_ONLY',
        ancillary='VALIDATED_EXACT_EVIDENCE_ONLY; NO_BROAD_CSMAR_CNRDS_SCAN',
        interval_count=len(intervals))



def require_private_output(path, *, repository):
    if path.resolve().is_relative_to(repository.resolve()):
        raise ValueError('PRIVATE_OUTPUT_MUST_BE_OUTSIDE_REPOSITORY')



def publish(private, output, *, repository):
    """Publish derived risk locations/counts, never commercial observations."""
    require_private_output(private, repository=repository)
    summary = json.loads((private / 'summary.json').read_bytes())
    if summary['safety'] != list(SAFETY) or summary['selection_filter_permitted'] is not False:
        raise ValueError('PRIVACY_OR_FINANCIAL_GATE')
    output.mkdir(parents=True, exist_ok=False)
    summary['private_artifact_sha256'] = {name: digest((private / name).read_bytes()) for name in
        ['execution-risk.csv', 'valuation-gaps.csv', 'status-enums.csv', 'sidecar-coverage.csv',
         'valuation-intervals.json', 'data-coverage.json', 'summary.json']}
    dump(output / 'summary.json', summary)
    dump(output / 'data-coverage.json', summary['securities'])
    risk = pd.read_csv(private / 'execution-risk.csv', dtype={'raw_value': str}, keep_default_na=False)
    risk['raw_value'] = 'REDACTED_COMMERCIAL_OBSERVATION'
    groups = [c for c in RISK_COLUMNS if c != 'date']
    risk = risk.groupby(groups, dropna=False, sort=True).date.agg(
        date='min', end_date='max', affected_sessions='size',
        affected_dates=lambda days: ';'.join(sorted(days))).reset_index()
    risk.to_csv(output / 'execution-risk.csv', index=False)
    gaps = pd.read_csv(private / 'valuation-gaps.csv')
    gaps = gaps.drop(columns=['last_real_close', 'next_real_close'])
    gaps.to_csv(output / 'valuation-gaps.csv', index=False)
    for name in ['status-enums.csv', 'sidecar-coverage.csv']:
        # Enum inventories are aggregate counts, not supplier security-date rows.
        (output / name).write_bytes((private / name).read_bytes())
    intervals = json.loads((private / 'valuation-intervals.json').read_bytes())
    dump(output / 'valuation-intervals.json', intervals)

