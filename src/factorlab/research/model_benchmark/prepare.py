"""Prepare frozen common factors from the preserved vendor-adjusted snapshot."""
from pathlib import Path
import json

import numpy as np
import pandas as pd
from sklearn.impute import SimpleImputer
from sklearn.preprocessing import StandardScaler

from factorlab.dataset.identity import file_hash, json_hash
from factorlab.factors.registry import compute_factors
from .exchange import write_bundle, QUALIFICATION


def prepare_snapshot(source, protocol, destination):
    """Create annual common matrices without looking at model test performance.

    Adjusted opens supply a prediction target proxy only. They are never
    submitted as nominal execution prices or as a corporate-action ledger.
    """
    if protocol['status'] != 'IMPLEMENTATION_FROZEN_FINANCIAL_PENDING':
        raise ValueError('Implementation protocol must be frozen before preparation')
    source, destination = Path(source), Path(destination)
    receipt = json.loads((source / 'source.json').read_text(encoding='utf-8'))
    symbols = protocol['universe']['symbols']
    features = protocol['features']
    parts, provenance = [], {}
    for symbol in symbols:
        path = source / 'raw' / (symbol + '.json')
        digest = file_hash(path)
        if digest != receipt['symbols'][symbol]['sha256']:
            raise ValueError('Source differs from frozen vendor receipt: ' + symbol)
        raw = json.loads(path.read_text(encoding='utf-8'))['chart']['result'][0]
        if raw['meta']['symbol'] != symbol or raw['meta']['currency'] != 'USD':
            raise ValueError('Unexpected source security or currency')
        quote = raw['indicators']['quote'][0]
        close = np.asarray(quote['close'], dtype=float)
        adj = np.asarray(raw['indicators']['adjclose'][0]['adjclose'], dtype=float)
        dates = pd.to_datetime(raw['timestamp'], unit='s', utc=True).tz_convert('America/New_York').tz_localize(None).normalize()
        frame = pd.DataFrame(dict(date=dates, symbol=symbol, adj_close=adj,
                                  adjusted_open=np.asarray(quote['open'], dtype=float) * adj / close))
        if frame.duplicated(['date', 'symbol']).any() or not np.isfinite(frame[['adj_close', 'adjusted_open']]).all().all():
            raise ValueError('Invalid snapshot bars')
        parts.append(frame)
        provenance[symbol] = digest
    bars = pd.concat(parts, ignore_index=True).sort_values(['symbol', 'date']).reset_index(drop=True)
    counts = bars.groupby('date').symbol.nunique()
    if not counts.eq(len(symbols)).all():
        raise ValueError('Common panel has incomplete security/date coverage')
    panel = compute_factors(bars, features)
    grouped = panel.groupby('symbol', sort=False).adjusted_open
    panel['economic_label'] = grouped.shift(-2) / grouped.shift(-1) - 1
    # Eligibility uses only signal-time feature history, not future label coverage.
    panel = panel.loc[np.isfinite(panel[features]).all(axis=1)].copy()
    calendar = pd.DatetimeIndex(sorted(bars.date.unique()))
    bundles = []
    destination.mkdir(parents=True, exist_ok=False)
    for year in protocol['folds']['test_years']:
        train_days = calendar[(calendar >= protocol['folds']['train_start']) &
                              (calendar <= f'{year-1}-06-30')][:-2]
        valid_days = calendar[(calendar >= f'{year-1}-07-01') &
                              (calendar <= f'{year-1}-12-31')][:-2]
        test_days = calendar[(calendar >= f'{year}-01-01') & (calendar <= f'{year}-12-31')]
        frames = {role: panel.loc[panel.date.isin(days)].copy()
                  for role, days in [('train', train_days), ('valid', valid_days), ('test', test_days)]}
        for role, frame in frames.items():
            if role != 'test' and not np.isfinite(frame.economic_label).all():
                raise ValueError('Fit windows contain unavailable labels')
            if role != 'test':
                daily = frame.groupby('date').economic_label
                sd = daily.transform(lambda v: v.std(ddof=0))
                if not sd.gt(0).all():
                    raise ValueError('Constant fitting-label cross section')
                frame['label'] = (frame.economic_label - daily.transform('mean')) / sd
            else:
                # Scores target the fitting-label scale; raw return error is separate.
                daily = frame.groupby('date').economic_label
                frame['label'] = (frame.economic_label - daily.transform('mean')) / daily.transform(lambda v: v.std(ddof=0)).replace(0, np.nan)
            frame['sample_weight'] = 1.0
        imputer = SimpleImputer(strategy='median')
        scaler = StandardScaler()
        train_x = imputer.fit_transform(frames['train'][features])
        scaler.fit(train_x)
        for frame in frames.values():
            frame[features] = scaler.transform(imputer.transform(frame[features]))
        identity = dict(source_id=json_hash(provenance), raw_artifacts=provenance,
                        protocol_id=json_hash(protocol), feature_id=json_hash(dict(names=features, source='factorlab_existing_registry')),
                        qualification=QUALIFICATION, fold=year,
                        preprocessing=dict(median=imputer.statistics_.tolist(), mean=scaler.mean_.tolist(), scale=scaler.scale_.tolist()),
                        label=protocol['label'], label_transform=protocol['label_transform'],
                        feature_code={name: file_hash(Path(__file__).parents[2] / 'factors' / name)
                                      for name in ['registry.py', 'base.py', 'momentum.py', 'volatility.py', 'trend.py']})
        manifest = write_bundle(destination / str(year), frames, features, identity=identity)
        bundles.append(dict(year=year, bundle_id=manifest['bundle_id'], partitions=manifest['partitions']))
    summary = dict(schema_version=1, qualification=QUALIFICATION, protocol_id=json_hash(protocol),
                   source_id=json_hash(provenance), symbols=symbols, features=features,
                   source_rows=len(bars), feature_ready_rows=len(panel),
                   first=str(calendar[0].date()), last=str(calendar[-1].date()), bundles=bundles)
    (destination / 'preparation.json').write_text(json.dumps(summary, indent=2, allow_nan=False), encoding='utf-8')
    return summary
