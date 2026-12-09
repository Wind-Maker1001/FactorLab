from __future__ import annotations
import pandas as pd

def profile(frame: pd.DataFrame, keys: list[str]) -> dict:
    dates = pd.to_datetime(frame['date'])
    numeric = frame.select_dtypes(include='number')
    result = {
        'rows': len(frame), 'unique_keys': len(frame.drop_duplicates(keys)),
        'duplicate_excess': int(frame.duplicated(keys).sum()),
        'start': str(dates.min().date()), 'end': str(dates.max().date()),
        'observed_dates': int(dates.nunique()),
        'securities': int(frame['instrument' if 'instrument' in frame else 'symbol'].nunique()),
        'nulls': {str(k): int(v) for k, v in frame.isna().sum().items()},
        'nonfinite_nonnull': {str(k): int(((v == float('inf')) | (v == -float('inf'))).sum()) for k, v in numeric.items()},
        'fields': {str(k): str(v) for k, v in frame.dtypes.items()},
    }
    prices = ['raw_open', 'raw_high', 'raw_low', 'raw_close'] if 'raw_open' in frame else ['open', 'high', 'low', 'close']
    if set(prices).issubset(frame):
        o, h, l, c = (frame[x] for x in prices)
        result['nonpositive_price_rows'] = int((frame[prices] <= 0).any(axis=1).sum())
        result['ohlc_order_rows'] = int(((h < l) | (h < o) | (h < c) | (l > o) | (l > c)).sum())
    result['negative_volume_rows'] = int((frame['volume'] < 0).sum()) if 'volume' in frame else None
    result['negative_amount_rows'] = int((frame['amount'] < 0).sum()) if 'amount' in frame else None
    return result
