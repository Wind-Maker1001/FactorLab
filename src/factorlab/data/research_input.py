"""Pinned retrospective raw-price inputs; no historical knowledge admission."""
from dataclasses import asdict
from io import BytesIO
import json
from pathlib import Path
import time

from factorlab._identity import file_hash, software_identity

import numpy as np
import pandas as pd

from factorlab.data.evidence import sha256, utc_now
from factorlab.data.hub.contracts import QueryResult, SourceMetadata, UnsupportedQueryError
from factorlab.errors import SchemaError

SAFETY = ['NO LIVE MONEY', 'PIT_UNVERIFIED', 'HFQ_UNVERIFIED', 'FORMAL_ADMISSION_BLOCKED']
FIELDS = ['date', 'symbol', 'raw_open', 'raw_high', 'raw_low', 'raw_close', 'volume', 'trade_status', 'is_st']
PRICES = FIELDS[2:6]


def quality(bars, symbols, start, end):
    """Retain every observed key, and qualify only contiguous complete sessions."""
    if not set(FIELDS).issubset(bars):
        raise SchemaError('missing required raw execution fields')
    b = bars[FIELDS].copy()
    b['date'] = pd.to_datetime(b.date, errors='raise')
    if (b.empty or b.date.isna().any() or b.date.dt.tz is not None
            or not b.date.equals(b.date.dt.normalize())
            or b.duplicated(['date', 'symbol']).any()
            or not set(b.symbol).issubset(symbols)
            or not b.date.between(start, end).all()):
        raise SchemaError('invalid research input keys/scope')
    b = b.sort_values(['date', 'symbol']).reset_index(drop=True)
    numeric = b[PRICES + ['volume']].apply(pd.to_numeric, errors='coerce')
    finite = pd.Series(np.isfinite(numeric).all(axis=1), index=b.index)
    positive = numeric[PRICES].gt(0).all(axis=1) & numeric.volume.ge(0)
    ohlc = (numeric.raw_low.le(numeric[['raw_open', 'raw_close']].min(axis=1))
            & numeric.raw_high.ge(numeric[['raw_open', 'raw_close']].max(axis=1))
            & numeric.raw_low.le(numeric.raw_high))
    status = b.trade_status.isin([0, 1]) & b.is_st.isin([0, 1])
    ready = finite & positive & ohlc & status & b.trade_status.eq(1) & numeric.volume.gt(0)
    reasons = pd.Series('READY', index=b.index)
    reasons.loc[~ohlc | ~positive] = 'INVALID_OHLC_OR_VOLUME'
    reasons.loc[~finite] = 'MISSING_OR_NONFINITE_RAW_FIELDS'
    reasons.loc[b.trade_status.eq(0)] = 'SUSPENDED_OR_VENDOR_FILL_NO_CLOSE_MARK'
    reasons.loc[~status] = 'UNKNOWN_STATUS'
    reasons.loc[b.trade_status.eq(1) & numeric.volume.le(0)] = 'NORMAL_STATUS_WITHOUT_VOLUME'
    sessions = pd.DatetimeIndex(sorted(b.date.unique()))
    records = []
    for symbol in symbols:
        part = b.loc[b.symbol.eq(symbol)]
        mask = pd.Series(False, index=sessions)
        mask.loc[part.date] = ready.loc[part.index].to_numpy()
        runs, first = [], None
        for index, (day, valid) in enumerate(mask.items()):
            if valid and first is None:
                first = index
            if first is not None and (not valid or index == len(mask) - 1):
                last = index if valid else index - 1
                runs.append(dict(start=str(sessions[first].date()), end=str(sessions[last].date()), sessions=last-first+1))
                first = None
        missing = len(sessions.difference(part.date))
        accepted = int(ready.loc[part.index].sum())
        records.append(dict(symbol=symbol, status='RESEARCH_INPUT_READY' if accepted == len(sessions) else ('PARTIAL' if accepted else 'BLOCKED'),
            observed_rows=len(part), ready_rows=accepted, missing_keys=missing,
            first_observed=None if part.empty else str(part.date.min().date()),
            last_observed=None if part.empty else str(part.date.max().date()),
            listing_boundary='OBSERVATION_ONLY; LISTING_AND_DELISTING_UNKNOWN',
            rejected=reasons.loc[part.index].loc[lambda x: x.ne('READY')].value_counts().to_dict(), intervals=runs))
    jumps = b.groupby('symbol', sort=False).raw_close.pct_change(fill_method=None).abs().gt(.2)
    return dict(securities=records, sessions=len(sessions), observed_rows=len(b), ready_rows=int(ready.sum()),
        rejected_rows=int((~ready).sum()), rejected_reasons=reasons.loc[~ready].value_counts().to_dict(),
        missing_keys=sum(r['missing_keys'] for r in records), possible_action_jump_rows=int(jumps.sum()),
        years={str(y): int(sum(sessions.year == y)) for y in sorted(set(sessions.year))})


def _json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def prepare(config_path, source_root, raw_root, output):
    """Bind an existing single normalized snapshot without duplicating its prices."""
    clock = time.perf_counter()
    config = json.loads(Path(config_path).read_text(encoding='utf-8'))
    root, output = Path(source_root), Path(output)
    payload = (root / 'manifest.json').read_bytes()
    if sha256(payload) != config['source_manifest_sha256']:
        raise SchemaError('source manifest identity mismatch')
    original = json.loads(payload)
    if original['schema'] != 'P5_R03_CSMAR_PRIVATE_V1':
        raise SchemaError('unsupported prepared source')
    data = (root / 'bars.parquet').read_bytes()
    if sha256(data) != original['bars_sha256']:
        raise SchemaError('consumed bars identity mismatch')
    checked = {}
    for ref in original['references']:
        name = ref['source_name']
        if Path(name).name != name:
            raise SchemaError('source basename required')
        if name not in checked:
            path = Path(raw_root) / name
            checked[name] = dict(sha256=file_hash(path), bytes=path.stat().st_size)
        if checked[name] != dict(sha256=ref['source_sha256'], bytes=ref['source_bytes']):
            raise SchemaError('original source identity mismatch')
    bars = pd.read_parquet(BytesIO(data))
    report = quality(bars, config['symbols'], config['start'], config['end'])
    output.mkdir(parents=True, exist_ok=False)
    _json(output / 'config.json', config)
    _json(output / 'quality.json', report)
    meta = SourceMetadata(source_id='CSMAR_TRDNEW_Dalyr_CANDIDATE', data_version='sha256:' + original['bars_sha256'],
        calendar_kind='OBSERVED_SECURITY_SESSIONS_ONLY', coverage='FIXED_24_RETROSPECTIVE; NO_FILL',
        provenance=dict(references=original['references'], original_sources_verified=checked,
            supplier_version='UNKNOWN', historical_first_available='UNKNOWN', revision_chain='UNKNOWN',
            corporate_actions='UNKNOWN; PRICE_JUMPS_ARE_CANDIDATES_ONLY', historical_membership='UNKNOWN',
            adjusted_price='adj_close=Adjprcwd; COMPARABLE_REINVESTMENT_CLOSE; NOT_CONSUMED'),
        field_semantics={**{c: dict(unit='CNY/share', native_field=n) for c,n in zip(PRICES,['Opnprc','Hiprc','Loprc','Clsprc'])},
            'volume': dict(unit='shares', native_field='Dnshrtrd'),
            'trade_status': dict(mapping='volume>0 AND Filling=0; Filling=2 excluded upstream; 0=nontrading'),
            'is_st': dict(mapping='Trdsta in {2,3,5,6,8,9,11,12,14,15}'),
            'precision': dict(value='native reviewed decimal conversion to float64; no new rounding')})
    full_securities = sum(r['status'] == 'RESEARCH_INPUT_READY' for r in report['securities'])
    status = ('P6_D01_RESEARCH_INPUT_READY' if full_securities >= 12 else
              ('P6_D01_PARTIAL' if report['ready_rows'] else 'P6_D01_BLOCKED'))
    manifest = dict(schema='P6_D01_RESEARCH_INPUT_V1', status=status,
        safety=SAFETY, formal_admission=False, historical_pit=False, hfq_verified=False,
        source_manifest_sha256=config['source_manifest_sha256'], bars_sha256=original['bars_sha256'],
        snapshot='EXTERNAL_IMMUTABLE_P5_R03_BARS; NO_DUPLICATE_PARQUET', metadata=asdict(meta),
        quality_sha256=file_hash(output / 'quality.json'), config_sha256=file_hash(output / 'config.json'),
        mapping_version='CSMAR_MARKET_CANDIDATE_V1_RAW_ONLY',
        code_commit=software_identity()['git_commit'],
        implementation_sha256=file_hash(Path(__file__)),
        implementation_files={str(p.relative_to(Path(__file__).resolve().parents[3])).replace('\\', '/'): file_hash(p)
            for p in (Path(__file__), Path(__file__).parent / 'csmar/prepare.py', Path(__file__).parent / 'csmar/profiles.py', Path(__file__).parent / 'hub/contracts.py')},
        prepared_at=utc_now(),
        consumed_bytes=len(data), elapsed_seconds=time.perf_counter()-clock)
    _json(output / 'manifest.json', manifest)
    return manifest, report


class ResearchInputAdapter:
    """Expose only explicitly qualified intervals, never a PIT query or filled mark."""
    capabilities = frozenset({'daily_bars', 'security_status', 'observed_sessions'})

    def __init__(self, root, source_root, expected_manifest):
        root = Path(root)
        payload = (root / 'manifest.json').read_bytes()
        if sha256(payload) != expected_manifest:
            raise SchemaError('research manifest identity mismatch')
        self.manifest = json.loads(payload)
        if self.manifest['schema'] != 'P6_D01_RESEARCH_INPUT_V1' or self.manifest['safety'] != SAFETY or any(self.manifest[k] for k in ('formal_admission','historical_pit','hfq_verified')):
            raise SchemaError('research-only contract required')
        for name in ('config', 'quality'):
            payload = (root / (name + '.json')).read_bytes()
            if sha256(payload) != self.manifest[name + '_sha256']:
                raise SchemaError(name + ' identity mismatch')
            setattr(self, name, json.loads(payload))
        source_root = Path(source_root)
        if file_hash(source_root / 'manifest.json') != self.manifest['source_manifest_sha256']:
            raise SchemaError('source manifest identity mismatch')
        payload = (source_root / 'bars.parquet').read_bytes()
        if sha256(payload) != self.manifest['bars_sha256']:
            raise SchemaError('bars identity mismatch')
        self.bars = pd.read_parquet(BytesIO(payload))[FIELDS]
        if quality(self.bars, self.config['symbols'], self.config['start'], self.config['end']) != self.quality:
            raise SchemaError('quality replay mismatch')

    def read(self, kind, *, symbol, security_id, start, end, knowledge_as_of):
        if knowledge_as_of is not None:
            raise UnsupportedQueryError('historical PIT unavailable')
        if kind not in self.capabilities or security_id is not None:
            raise UnsupportedQueryError('unsupported research query')
        entry = next((r for r in self.quality['securities'] if r['symbol'] == symbol), None)
        if entry is None or not any(r['start'] <= start <= end <= r['end'] for r in entry['intervals']):
            raise UnsupportedQueryError('window crosses rejected or missing execution sessions')
        frame = self.bars.loc[self.bars.symbol.eq(symbol) & self.bars.date.between(start, end)].copy()
        if kind == 'observed_sessions':
            frame = pd.DatetimeIndex(frame.date)
        elif kind == 'security_status':
            frame = frame[['date', 'symbol', 'trade_status', 'is_st']]
        return QueryResult(frame, SourceMetadata(**self.manifest['metadata']))


KEYS = ["date", "symbol"]


def require_raw(config):
    if config['price_basis'] != 'RAW_PRICE_EXPLORATORY':
        raise ValueError('HFQ_UNVERIFIED: only explicitly named RAW_PRICE_EXPLORATORY is permitted')


def check_source_identity(actual, expected):
    pins = {(r['archive'], r['member']): r['actual_sha256'] for r in expected if 'archive' in r}
    for row in actual:
        if pins.get((row['archive'], row['member'])) != row['actual_sha256']:
            raise ValueError('data identity drift: ' + row['archive'] + '/' + row['member'])
        if row.get('hash_matches_receipt') is False:
            raise ValueError('vendor receipt identity drift')


def build_panel(bars, members, calendar, config, *, snapshot, refs, target, history_sessions, holding_sessions, data_source):
    """Normalize on signal-known eligibility, never future-label availability."""
    require_raw(config)
    dates = pd.DatetimeIndex(calendar)
    if dates.has_duplicates or not dates.is_monotonic_increasing:
        raise ValueError('calendar must be unique and increasing')
    if bars.duplicated(KEYS).any() or members.duplicated(KEYS).any():
        raise ValueError('duplicate security-date identity')
    symbols = sorted(bars.symbol.unique())
    grid = pd.MultiIndex.from_product([symbols, dates], names=['symbol', 'date'])
    panel = bars.set_index(['symbol', 'date']).reindex(grid).reset_index()
    values = panel[PRICES + ['volume']].to_numpy(dtype=float)
    ready = (np.isfinite(values).all(axis=1) & panel[PRICES].gt(0).all(axis=1)
             & panel.volume.gt(0) & panel.suspended.eq(0) & panel.st_status.eq(0)
             & panel.raw_low.le(panel[['raw_open', 'raw_close']].min(axis=1))
             & panel.raw_high.ge(panel[['raw_open', 'raw_close']].max(axis=1))
             & panel.raw_low.le(panel.raw_high))
    missing_keys = int(panel.raw_open.isna().sum())
    invalid_ohlc = int((panel.raw_low.gt(panel[['raw_open', 'raw_close']].min(axis=1)) | panel.raw_high.lt(panel[['raw_open', 'raw_close']].max(axis=1))).sum())
    panel.loc[~ready, PRICES + ['volume']] = np.nan
    # Interpreter requires its full whitelist; unavailable, unused fields stay NaN.
    from factorlab.factors.expression_contracts import FIELDS as expression_fields
    from factorlab.factors.registry_v2 import FactorDataContext
    for name in expression_fields:
        if name != 'RET1' and name not in panel:
            panel[name] = np.nan
    features = snapshot.compute(panel, refs, calendar=dates, context=FactorDataContext(data_source=data_source))
    names = [ref.factor_id for ref in refs]
    history_ready = ready.groupby(panel.symbol, sort=False).transform(lambda v: v.rolling(history_sessions, min_periods=history_sessions).sum().eq(history_sessions))
    eligible = members.merge(panel[KEYS].assign(signal_ready=history_ready.to_numpy()), on=KEYS, how='left', validate='one_to_one')
    eligible = eligible.merge(features, on=KEYS, how='left', validate='one_to_one')
    signal = eligible.signal_ready.eq(True) & eligible[names].notna().all(axis=1)
    scaled = eligible.loc[signal, KEYS + names].copy()
    grouped = scaled.groupby('date')[names]
    mu, sigma = grouped.transform('mean'), grouped.transform(lambda v: v.std(ddof=0))
    scaled[names] = (scaled[names] - mu) / sigma.replace(0, np.nan)
    grouped_panel = panel.groupby('symbol', sort=False)
    entry = grouped_panel.raw_open.shift(-1)
    exit_price = grouped_panel.raw_open.shift(-(holding_sessions + 1))
    path = pd.Series(ready.to_numpy(), index=panel.index)
    valid_path = path.copy()
    for offset in range(1, holding_sessions + 2):
        valid_path &= path.groupby(panel.symbol, sort=False).shift(-offset).eq(True)
    labels = panel[KEYS].copy()
    labels[target] = (exit_price / entry - 1).where(valid_path)
    jump = grouped_panel.raw_close.pct_change(fill_method=None).abs().gt(0.2)
    jump_path = jump.copy()
    for offset in range(1, holding_sessions + 2):
        jump_path |= jump.groupby(panel.symbol, sort=False).shift(-offset).eq(True)
    labels['possible_action_jump_path'] = jump_path
    position = dates.get_indexer(panel.date)
    for name, offset in [('entry_date', 1), ('exit_date', holding_sessions + 1)]:
        labels[name] = pd.to_datetime([dates[p + offset] if p + offset < len(dates) else pd.NaT for p in position])
    combined = scaled.merge(labels, on=KEYS, validate='one_to_one')
    complete = combined[names + [target]].notna().all(axis=1)
    data = combined.loc[complete].sort_values(KEYS).reset_index(drop=True)
    counts = data.groupby('date').symbol.transform('size')
    data = data.loc[counts.ge(config['minimum_cross_section'])].reset_index(drop=True)
    profile = dict(member_days=len(members), signal_feature_ready=int(signal.sum()),
        complete_feature_label_rows=int(complete.sum()), common_rows=len(data), common_dates=int(data.date.nunique()),
        missing_raw_open_grid_rows=missing_keys, rejected_grid_rows=int((~ready).sum()),
        common_possible_action_jump_paths=int(data.possible_action_jump_path.sum()),
        suspended_source_rows=int(panel.suspended.eq(1).sum()),
        unknown_status_grid_rows=int((~panel.suspended.isin([0, 1]) | panel.st_status.isna()).sum()),
        nonfinite_ohlcv_grid_rows=int((~np.isfinite(values).all(axis=1)).sum()),
        invalid_ohlc_source_rows=invalid_ohlc,
        feature_missing_rate={n: float(eligible[n].isna().mean()) for n in names},
        feature_coverage=float(signal.mean()), label_evaluable_given_features=float(complete.mean()),
        label_evaluable_member_rate=float(eligible[KEYS].merge(labels, on=KEYS, how='left')[target].notna().mean()))
    return data, profile, snapshot, refs


def signal_candidates(bars, members, calendar, *, snapshot, refs, history_sessions, data_source):
    """Compute only trailing signal features, independently of label availability."""
    dates = pd.DatetimeIndex(calendar)
    if bars.duplicated(KEYS).any() or members.duplicated(KEYS).any():
        raise ValueError('duplicate signal input keys')
    grid = pd.MultiIndex.from_product([sorted(bars.symbol.unique()), dates], names=['symbol', 'date'])
    panel = bars.set_index(['symbol', 'date']).reindex(grid).reset_index()
    values = panel[PRICES + ['volume']].to_numpy(dtype=float)
    ready = (np.isfinite(values).all(axis=1) & panel[PRICES].gt(0).all(axis=1)
        & panel.volume.gt(0) & panel.suspended.eq(0) & panel.st_status.eq(0)
        & panel.raw_low.le(panel[['raw_open', 'raw_close']].min(axis=1))
        & panel.raw_high.ge(panel[['raw_open', 'raw_close']].max(axis=1))
        & panel.raw_low.le(panel.raw_high))
    panel.loc[~ready, PRICES + ['volume']] = np.nan
    from factorlab.factors.expression_contracts import FIELDS as expression_fields
    from factorlab.factors.registry_v2 import FactorDataContext
    for name in expression_fields:
        if name != 'RET1' and name not in panel:
            panel[name] = np.nan
    features = snapshot.compute(panel, refs, calendar=dates,
        context=FactorDataContext(data_source=data_source))
    names = [ref.factor_id for ref in refs]
    trailing = ready.groupby(panel.symbol, sort=False).transform(lambda v: v.rolling(history_sessions, min_periods=history_sessions).sum().eq(history_sessions))
    eligible = members.merge(panel[KEYS].assign(signal_ready=trailing.to_numpy()), on=KEYS, validate='one_to_one')
    eligible = eligible.merge(features, on=KEYS, how='left', validate='one_to_one')
    data = eligible.loc[eligible.signal_ready.eq(True) & eligible[names].notna().all(axis=1), KEYS + names].copy()
    grouped = data.groupby('date')[names]
    data[names] = (data[names] - grouped.transform('mean')) / grouped.transform(lambda v: v.std(ddof=0)).replace(0, np.nan)
    return data.loc[data[names].notna().all(axis=1)].sort_values(KEYS).reset_index(drop=True)


def eligible_symbols(adapter, start, end):
    """Use only source-qualified uninterrupted intervals; never fill a price."""
    return [r['symbol'] for r in adapter.quality['securities']
            if any(i['start'] <= start and i['end'] >= end for i in r['intervals'])]


import zipfile
import pyarrow as pa
import pyarrow.parquet as pq
from factorlab.data.hub.contracts import UnsupportedQueryError
from factorlab.data.units import bigquant_field_semantics
from factorlab.data.evidence import json_bytes, table_sha256

OHLC = ["open", "high", "low", "close"]
STATUS = ["st_status", "is_risk_warning", "suspended", "price_limit_status", "exdr"]
digest = sha256

def normalize(codes):
    return codes.str.replace('.XSHG', '.SH', regex=False).str.replace('.XSHE', '.SZ', regex=False)

class Archive:
    def __init__(self, root, category, manifest):
        self.category = category
        self.zip = zipfile.ZipFile(root / (category + '.zip'))
        self.names = self.zip.namelist()
        self.manifest = manifest
        self.physical_rows = 0
        self.bytes = 0
        self.parts = 0

    def metadata(self):
        tables = {}
        for name in self.names:
            if not name.endswith('/schema.json'):
                continue
            table = name.split('/')[1]
            schema = self.zip.read(name)
            prefix = f'{self.category}/{table}/'
            receipts = [json.loads(self.zip.read(n)) for n in self.names
                        if n.startswith(prefix) and n.endswith('.receipt.json')]
            tables[table] = {'fields': json.loads(schema)['fields'], 'schema_sha256': digest(schema),
                             'partitions': len(receipts),
                             'receipt_rows_claim': sum(r['rows'] for r in receipts),
                             'query_start_claim': min((r['window_start'] for r in receipts if r.get('window_start')), default=None),
                             'query_end_claim': max((r['window_end'] for r in receipts if r.get('window_end')), default=None),
                             'evidence_level': 'SCHEMA_AND_RECEIPTS_NOT_ROW_COVERAGE'}
        return tables

    def read(self, table, columns=None, start=None, end=None, symbols=None):
        prefix = f'{self.category}/{table}/'
        frames = []
        for name in self.names:
            if not name.startswith(prefix) or not name.endswith('.parquet'):
                continue
            receipt_name = name + '.receipt.json'
            receipt = json.loads(self.zip.read(receipt_name))
            lo, hi = receipt.get('window_start'), receipt.get('window_end')
            if lo and start is not None and pd.Timestamp(hi) < start:
                continue
            if hi and end is not None and pd.Timestamp(lo) > end:
                continue
            raw = self.zip.read(name)
            actual_hash = digest(raw)
            data = pq.read_table(pa.BufferReader(raw), columns=columns)
            self.manifest.append({'archive': self.category + '.zip', 'member': name,
                                  'actual_sha256': actual_hash, 'receipt_sha256': receipt['sha256'],
                                  'hash_matches_receipt': actual_hash == receipt['sha256'],
                                  'exported_at_utc': receipt['exported_at_utc'],
                                  'physical_rows': data.num_rows, 'uncompressed_bytes': len(raw),
                                  'selected_columns': columns})
            self.physical_rows += data.num_rows
            self.bytes += len(raw)
            self.parts += 1
            frame = data.to_pandas().rename(columns={'instrument': 'symbol'})
            if 'date' in frame:
                frame['date'] = pd.to_datetime(frame['date'])
                if start is not None:
                    frame = frame.loc[frame.date.ge(start)]
                if end is not None:
                    frame = frame.loc[frame.date.le(end)]
            if symbols is not None:
                frame = frame.loc[frame.symbol.isin(symbols)]
            frames.append(frame)
        return pd.concat(frames, ignore_index=True)

class SelectedTableAdapter:
    """Retrospective, content-pinned table; no historical availability contract."""
    capabilities = frozenset({'daily_bars'})

    def __init__(self, frame, metadata):
        self.frame, self.metadata = frame, metadata

    def read(self, kind, *, symbol, start, end, knowledge_as_of, **kwargs):
        if knowledge_as_of is not None:
            raise UnsupportedQueryError('historical availability UNKNOWN')
        selected = self.frame.loc[self.frame.symbol.eq(symbol) & self.frame.date.between(start, end)]
        return QueryResult(selected.copy(), self.metadata)

def load_research(root, membership_zip, *, symbols, start, end, benchmark_symbol, membership_label):
    """Load six independent research inputs, rejecting consumed partition receipt mismatches."""
    manifest = []
    inputs = {}
    lo, hi = pd.Timestamp(start), pd.Timestamp(end)

    def read(category, table, columns, selected_symbols):
        archive = Archive(Path(root), category, manifest)
        begin = len(manifest)
        try:
            frame = archive.read(table, columns, lo, hi, selected_symbols)
        finally:
            archive.zip.close()
        entries = manifest[begin:]
        if any(not row['hash_matches_receipt'] for row in entries):
            raise ValueError('Research partition differs from receipt: ' + table)
        # Only selected partitions define this version, not today's whole archive.
        return frame, entries

    def result(kind, frame, entries, source='BigQuant'):
        content = table_sha256(frame)
        version = 'sha256:' + sha256(json_bytes(entries))
        inputs[kind] = QueryResult(frame, SourceMetadata(source, version,
            field_semantics=bigquant_field_semantics(kind) if source == 'BigQuant' else {},
            provenance=dict(source_kind='REAL_CANDIDATE', research_table_sha256=content,
                input_members=entries, historical_version='UNKNOWN',
                mapping='OBSERVED_SUPPLIER_CANDIDATE_NOT_CERTIFIED')))

    raw, raw_refs = read('stock', 'cn_stock_real_bar1d',
        ['date', 'instrument', *OHLC, 'volume', 'amount', 'turn'], set(symbols))
    adjusted, adj_refs = read('stock', 'cn_stock_bar1d', ['date', 'instrument', *OHLC], set(symbols))
    bars = raw.rename(columns={**{f: 'raw_' + f for f in OHLC}, 'turn': 'turnover'}).merge(
        adjusted.rename(columns={f: 'adj_' + f for f in OHLC}), on=['date', 'symbol'],
        how='outer', validate='one_to_one')
    result('bars', bars, raw_refs + adj_refs)
    dates, refs = read('common', 'trading_days', ['date', 'market_code'], None)
    result('calendar', dates.loc[dates.market_code.eq('CN'), ['date']].drop_duplicates().sort_values('date'), refs)
    benchmark, refs = read('index', 'cn_stock_index_bar1d', ['date', 'instrument', 'open'], {benchmark_symbol})
    result('benchmark', benchmark, refs)
    status, refs = read('stock', 'cn_stock_status', ['date', 'instrument', *STATUS], set(symbols))
    # Missing source states remain missing; never turn a null status into healthy.
    mapped = status[['date', 'symbol']].copy()
    mapped['trade_status'] = status.suspended.eq(0).astype(float).where(status.suspended.notna())
    mapped['is_st'] = status.st_status.ne(0).where(status.st_status.notna())
    result('status', mapped, refs)
    listings, refs = read('stock', 'cn_stock_basic_info', ['instrument', 'list_date', 'delist_date'], set(symbols))
    result('listings', listings.rename(columns={'list_date': 'listing_date'}), refs)
    with zipfile.ZipFile(membership_zip) as archive:
        payload = archive.read('members_daily.csv')
        receipt = archive.read('manifest.json')
    members = pd.read_csv(BytesIO(payload), encoding='utf-8-sig')
    members['date'] = pd.to_datetime(members.date)
    members['symbol'] = normalize(members.stock_code)
    members = members.loc[members.date.between(lo, hi) & members.symbol.isin(symbols), ['date', 'symbol']]
    result('membership', members, dict(member_sha256=sha256(payload), manifest_sha256=sha256(receipt)),
        source=membership_label)
    identities = {kind: (value.metadata.source_id, value.metadata.data_version) for kind, value in inputs.items()}
    adapter = SelectedTableAdapter(bars, inputs['bars'].metadata)
    return adapter, dict(inputs=inputs, identities=identities)
