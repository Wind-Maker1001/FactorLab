from __future__ import annotations
import pandas as pd

def quality_profile(frame, keys=(), date_column=None, code_column=None):
    """Exact within the supplied frame; candidate keys are not certified keys."""
    result = {'rows': len(frame), 'fields': {str(k): str(v) for k, v in frame.dtypes.items()},
              'nulls': {str(k): int(v) for k, v in frame.isna().sum().items()},
              'nonfinite_nonnull': {str(k): int(v.isin([float('inf'), -float('inf')]).sum())
                                     for k, v in frame.select_dtypes(include='number').items()},
              'key_status': 'CANDIDATE_NOT_VENDOR_CERTIFIED' if keys else 'UNKNOWN',
              'candidate_keys': list(keys), 'duplicate_excess': None, 'conflicting_keys': None,
              'economic_anomalies': 'NOT_CERTIFIED', 'calendar_anomalies': 'NOT_RUN_NO_CERTIFIED_CALENDAR'}
    if keys:
        result['null_key_rows'] = int(frame[list(keys)].isna().any(axis=1).sum())
        result['duplicate_excess'] = int(frame.duplicated(list(keys)).sum())
        distinct = frame.drop_duplicates()
        result['conflicting_keys'] = int(distinct.loc[distinct.duplicated(list(keys), keep=False), list(keys)].drop_duplicates().shape[0])
    result['date_fields'] = {str(c): {'min': str(frame[c].min()) if frame[c].notna().any() else None,
                                     'max': str(frame[c].max()) if frame[c].notna().any() else None}
                             for c in frame.select_dtypes(include='datetime')}
    if date_column:
        values = pd.to_datetime(frame[date_column], errors='coerce')
        result.update(date_min=str(values.min()) if values.notna().any() else None,
                      date_max=str(values.max()) if values.notna().any() else None,
                      invalid_date_rows=int((frame[date_column].notna() & values.isna()).sum()),
                      weekend_observations=int((values.dt.dayofweek >= 5).sum()),
                      weekend_interpretation='STATISTICAL_ONLY_NOT_CERTIFIED_TRADING_ERROR')
    if code_column:
        codes = frame[code_column].astype('string')
        pattern = r'\d{6}\.(SH|SZ|BJ)' if code_column == 'instrument' else r'\d{6}'
        result.update(securities=int(codes.nunique()), code_namespace='EXCHANGE_QUALIFIED' if code_column == 'instrument' else 'BARE_VENDOR_CODE_NOT_STABLE_ID',
                      code_format_anomalies=int((~codes.str.fullmatch(pattern, na=False)).sum()))
    for columns in [('open', 'high', 'low', 'close'), ('Dopnprc', 'Dhiprc', 'Dloprc', 'Dclsprc')]:
        if set(columns).issubset(frame):
            o, h, l, c = (pd.to_numeric(frame[x], errors='coerce') for x in columns)
            result['nonpositive_price_rows'] = int(((o <= 0) | (h <= 0) | (l <= 0) | (c <= 0)).sum())
            result['ohlc_order_rows'] = int(((h < l) | (h < o) | (h < c) | (l > o) | (l > c)).sum())
    numeric_columns = ['volume', 'amount'] + [c for c in frame if c not in ['Scode', 'Coname', 'Trddt']] if code_column == 'Scode' else ['volume', 'amount']
    for col in numeric_columns:
        if col in frame:
            numeric = pd.to_numeric(frame[col], errors='coerce')
            result[col + '_nonnumeric_nonnull'] = int((frame[col].notna() & numeric.isna()).sum())
            result[col + '_literal_dash_marker'] = int(frame[col].astype('string').eq('--').sum())
            result[col + '_numeric_nonfinite'] = int(numeric.isin([float('inf'), -float('inf')]).sum())
            if col in ['volume', 'amount', 'Dtrdvol', 'Dtrdamt']:
                result[col + '_negative'] = int((numeric < 0).sum())
    result['replacement_character_cells'] = sum(int(frame[c].astype('string').str.contains('�', regex=False, na=False).sum()) for c in frame.select_dtypes(include=['object', 'string']))
    return result


def overlaps(receipts):
    """Inclusive query-window intersections, not actual record collisions."""
    windows = sorted((r['window_start'], r['window_end']) for r in receipts if r.get('window_start') and r.get('window_end'))
    previous_end = None
    count = 0
    for start, end in windows:
        if previous_end is not None and start <= previous_end:
            count += 1
        previous_end = max(previous_end, end) if previous_end is not None else end
    return count
