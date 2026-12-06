"""Prepare identity-bound standard feature panels without fitting any model."""
from pathlib import Path
import json
import numpy as np
import pandas as pd

from factorlab.dataset.identity import file_hash, frame_hash, json_hash, seal, IDENTITY_ATTR
from factorlab.factors.registry import compute_factors
from factorlab.factors.standard import compute
from .standard import FAMILIES, load_protocol
from .standard_audit import definitions, SUBSETS


def load_standard_bars(source, symbols):
    """Load the original adjusted US panel and its verified raw identities."""
    source = Path(source)
    receipt = json.loads((source / 'source.json').read_text(encoding='utf-8'))
    parts, provenance = [], {}
    for symbol in symbols:
        path = source / 'raw' / (symbol + '.json')
        digest = file_hash(path)
        if digest != receipt['symbols'][symbol]['sha256']:
            raise ValueError('Source differs from preserved receipt: ' + symbol)
        raw = json.loads(path.read_text(encoding='utf-8'))['chart']['result'][0]
        quote = raw['indicators']['quote'][0]
        close = np.asarray(quote['close'], dtype=np.float64)
        adj = np.asarray(raw['indicators']['adjclose'][0]['adjclose'], dtype=np.float64)
        adjustment = adj / close
        dates = pd.to_datetime(raw['timestamp'], unit='s', utc=True).tz_convert('America/New_York').tz_localize(None).normalize()
        frame = pd.DataFrame({'date': dates, 'symbol': symbol})
        for field in ('open', 'high', 'low', 'close'):
            frame[field] = (np.asarray(quote[field], dtype=np.float64) * adjustment).astype('float32')
        frame['volume'] = np.asarray(quote['volume'], dtype=np.float32)
        frame['adj_close'] = frame.close
        frame['adjusted_open'] = np.asarray(quote['open'], dtype=np.float64) * adjustment
        parts.append(frame)
        provenance[symbol] = digest
    bars = pd.concat(parts, ignore_index=True).sort_values(['symbol', 'date']).reset_index(drop=True)
    if not bars.groupby('date').symbol.nunique().eq(len(symbols)).all():
        raise ValueError('Incomplete common US23 calendar')
    return bars, provenance


def standard_labels(bars):
    """Original next-open to second-open, population-standardized labels."""
    grouped = bars.groupby('symbol', sort=False)
    keys = bars[['date', 'symbol']].copy()
    keys['exit_date'] = grouped.date.shift(-2)
    keys['economic_label'] = grouped.adjusted_open.shift(-2).astype('float64') / grouped.adjusted_open.shift(-1).astype('float64') - 1
    daily = keys.groupby('date').economic_label
    keys['label'] = (keys.economic_label - daily.transform('mean')) / daily.transform(lambda v: v.std(ddof=0)).replace(0, np.nan)
    return keys


def prepare_standard(source, protocol_path, destination):
    protocol = load_protocol(protocol_path)
    destination = Path(destination)
    bars, provenance = load_standard_bars(source, protocol['universe']['symbols'])
    calendar = pd.DatetimeIndex(sorted(bars.date.unique()))
    keys = standard_labels(bars)
    destination.mkdir(parents=True, exist_ok=False)
    for family in FAMILIES:
        if family == 'fourfactor':
            names = ['MOM20', 'MOM60', 'VOL20', 'PRICE_MA20']
            computed = compute_factors(bars, names).set_index(['date', 'symbol'])
            values = computed.loc[pd.MultiIndex.from_frame(bars[['date', 'symbol']]), names].reset_index(drop=True)
        else:
            names = [d.name for d in definitions(family)]
            values = compute(bars, names, preset=SUBSETS[family])
        dataset = pd.concat([keys, values[names].astype('float64')], axis=1)
        dataset_id = seal(dict(source=json_hash(provenance), family=family,
                               features=names, frame=frame_hash(dataset)))
        dataset.attrs[IDENTITY_ATTR] = dataset_id
        family_root = destination / family
        family_root.mkdir()
        dataset.to_parquet(family_root / 'panel.parquet', index=False)
        for year in (2023, 2024, 2025):
            train_days = calendar[(calendar >= '2019-01-01') & (calendar <= f'{year-1}-06-30')][:-2]
            valid_days = calendar[(calendar >= f'{year-1}-07-01') & (calendar <= f'{year-1}-12-31')][:-2]
            test_days = calendar[(calendar >= f'{year}-01-01') & (calendar <= f'{year}-12-31')]
            partitions = {role: dict(start=str(days[0].date()), end=str(days[-1].date()),
                                     rows=int(dataset.date.isin(days).sum()))
                          for role, days in [('train', train_days), ('valid', valid_days), ('test', test_days)]}
            fold_root = family_root / str(year)
            fold_root.mkdir()
            manifest = dict(schema='P20_STANDARD_PANEL_V1', family=family, year=year,
                features=names, protocol_id=json_hash(protocol), dataset_identity=dataset_id,
                panel_sha256=file_hash(family_root / 'panel.parquet'),
                partitions=partitions, calendar=[str(d.date()) for d in calendar],
                decision_cutoff=str(test_days[0].date()), mature_label_boundary=str(calendar[calendar < test_days[0]][-1].date()))
            (fold_root / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    return dict(output=str(destination), source_id=json_hash(provenance), families=list(FAMILIES))
