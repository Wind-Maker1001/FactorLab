"""Coin Metrics snapshot normalization; pinned values are not historical vintages."""
import json

import numpy as np
import pandas as pd

from factorlab.integrations.binance.market import symbol_name

SOURCE = 'COINMETRICS_COMMUNITY_SNAPSHOT'
METRICS = {'AdrActCnt': 'ADDRESSES', 'SplyExNtv': 'NATIVE_ASSET',
           'FlowInExUSD': 'USD', 'FlowOutExUSD': 'USD'}
COLUMNS = ['symbol', 'observation_time', 'available_at', *METRICS, 'provider_status', 'source']


def validate_observations(frame, symbol):
    """Validate the fixed metric subset, retaining unknown metrics as missing."""
    frame = frame[COLUMNS].copy()
    for column in ['observation_time', 'available_at']:
        frame[column] = pd.to_datetime(frame[column], utc=True)
    frame[list(METRICS)] = frame[list(METRICS)].astype(float)
    values = frame[list(METRICS)]
    if (not frame.symbol.eq(symbol).all() or not frame.source.eq(SOURCE).all()
            or frame[['observation_time', 'available_at']].isna().any().any()
            or frame.observation_time.duplicated().any()
            or frame.observation_time.ne(frame.observation_time.dt.normalize()).any()
            or frame.available_at.lt(frame.observation_time).any()
            or values.isna().all(axis=1).any()
            or np.isinf(values.to_numpy()).any() or values.lt(0).any().any()):
        raise ValueError('invalid onchain snapshot observations')
    return frame.sort_values('observation_time').reset_index(drop=True)


def normalize_snapshot(content, acquired_at):
    """Normalize an API JSON snapshot, retaining source revision/status fields.

    available_at is local snapshot acquisition, never the metric date, file mtime
    or provider status-time. Those do not certify original publication.
    """
    data = json.loads(content)['data']
    if not data:
        raise ValueError('empty onchain snapshot')
    rows = []
    for row in data:
        symbol = symbol_name(row['asset'].upper())
        status = {key: value for key, value in row.items() if key.endswith(('-status', '-status-time'))}
        rows.append(dict(symbol=symbol, observation_time=row['time'], available_at=acquired_at,
            **{metric: row.get(metric, np.nan) for metric in METRICS},
            provider_status=json.dumps(status, sort_keys=True, separators=(',', ':')), source=SOURCE))
    frame = pd.DataFrame(rows)
    return {symbol: validate_observations(batch, symbol) for symbol, batch in frame.groupby('symbol')}
