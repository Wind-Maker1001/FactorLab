"""Observed-history panels with explicit decision-time eligibility."""
from dataclasses import dataclass, field
from copy import deepcopy
import json
from pathlib import Path

import numpy as np
import pandas as pd


@dataclass
class ResearchPanel:
    bars: dict[str, pd.DataFrame]
    funding: dict[str, pd.DataFrame]
    metadata: dict[str, dict]
    qualification: list[dict]
    data_version: dict | None = None
    source_identity: dict | None = None
    open_interest: dict[str, pd.DataFrame] = field(default_factory=dict)

    def oi_field(self, index, *, name='open_interest', retrospective=False, max_age='5min'):
        """Align OI to after-close instants for bar-open-labelled research rows."""
        from .open_interest import align_observations
        decisions = pd.DatetimeIndex(index) + pd.Timedelta(hours=1)
        values = {symbol: align_observations(frame, decisions, field=name,
                  retrospective=retrospective, max_age=max_age).to_numpy()
                  for symbol, frame in self.open_interest.items()}
        return pd.DataFrame(values, index=index).reindex(columns=self.bars)

    def field(self, name):
        """Align observed bars only; absent hours remain missing."""
        return pd.concat({symbol: frame[name] for symbol, frame in self.bars.items()}, axis=1)


class PreparedMarketPanel:
    """Caller-owned market snapshot with fields aligned once for a research batch.

    Only field-based market consumers are supported; raw bar mutation is not an
    input to this snapshot. Returned frames remain independently mutable.
    """

    def __init__(self, panel, fields):
        self._fields = {name: panel.field(name).copy() for name in fields}
        self.funding = {name: frame.copy() for name, frame in panel.funding.items()}
        self.metadata = deepcopy(panel.metadata)
        self.qualification = deepcopy(panel.qualification)
        self.data_version = deepcopy(panel.data_version)
        self.source_identity = deepcopy(panel.source_identity)

    def field(self, name):
        return self._fields[name].copy()


class ResearchPreparation:
    """Explicit run-scoped reuse of verified immutable source partitions.

    Close the scope after the research batch to release decoded source tables.
    Public panels remain caller-owned; shared source tables are never exposed.
    """

    def __init__(self):
        self._partitions = {}
        self.stats = {'partition_hits': 0, 'partition_reads': 0, 'read_bytes': 0, 'decoded_rows': 0}

    def read_partition(self, root, partition):
        from .data_versions import read_partition
        key = (str(Path(root).resolve()), partition['path'], partition['sha256'])
        if key not in self._partitions:
            self._partitions[key] = read_partition(root, partition)
            self.stats['partition_reads'] += 1
            self.stats['read_bytes'] += (Path(root) / partition['path']).stat().st_size
            self.stats['decoded_rows'] += len(self._partitions[key])
        else:
            self.stats['partition_hits'] += 1
        return self._partitions[key].copy()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self._partitions.clear()

    def load(self, root, version=None):
        return load_public_panel(root, version, preparation=self)


def load_public_panel(root, version=None, *, preparation=None, symbols=None):
    """Read observed history, optionally restricted to explicitly named symbols."""
    root = Path(root)
    data_version = None
    if (root / 'versions').is_dir():
        from .data_versions import DataVersionStore, read_partition
        data_version = DataVersionStore(root).manifest(version)
        manifest = {'symbols': {s: v['qualification'] for s, v in data_version['symbols'].items()}}
    else:
        manifest = json.loads((root / 'qualification_manifest.json').read_text(encoding='utf-8'))
    selected = tuple(manifest['symbols']) if symbols is None else tuple(symbols)
    if ((symbols is not None and not selected) or len(set(selected)) != len(selected)
            or set(selected) - manifest['symbols'].keys()):
        raise ValueError('symbols must be unique names present in the selected data version')
    bars, funding, metadata, qualification, oi = {}, {}, {}, [], {}
    for symbol in selected:
        recorded = manifest['symbols'][symbol]
        directory = root / symbol
        if data_version is None:
            frame = pd.read_parquet(directory / 'bars_1h.parquet')
            events = pd.read_parquet(directory / 'funding.parquet')
            rules_path = directory / 'current_rules.json'
            contract = json.loads(rules_path.read_text(encoding='utf-8')) if rules_path.exists() else None
        else:
            def read_parts(dataset, columns):
                reader = preparation.read_partition if preparation else read_partition
                parts = [reader(root, p) for key, p in sorted(data_version['partitions'].items())
                         if key.startswith(f'{symbol}/{dataset}/')]
                return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=columns)
            frame = read_parts('bars_1h', ['open_time', 'open', 'high', 'low', 'close', 'volume',
                                         'quote_volume', 'taker_buy_volume', 'taker_buy_quote_volume'])
            events = read_parts('funding', ['funding_time', 'funding_rate', 'mark_price'])
            contract = data_version['symbols'][symbol]['contract']
        if data_version is not None:
            observations = read_parts('open_interest', ['observation_time'])
        else:
            oi_path = directory / 'open_interest.parquet'
            observations = pd.read_parquet(oi_path) if oi_path.exists() else pd.DataFrame()
        if len(observations):
            oi[symbol] = observations
        frame = frame.set_index('open_time').sort_index()
        frame.index = pd.to_datetime(frame.index, utc=True)
        for name in ['open', 'high', 'low', 'close', 'volume', 'quote_volume',
                     'taker_buy_volume', 'taker_buy_quote_volume']:
            frame[name] = frame[name].astype(float)
        first, last = (frame.index.min(), frame.index.max()) if len(frame) else (None, None)
        onboard = pd.to_datetime(contract['onboardDate'], unit='ms', utc=True) if contract else None
        chronology_conflict = bool(len(frame) and onboard is not None and first < onboard)
        usable = bool(len(frame) and not chronology_conflict)
        qualification.append(dict(symbol=symbol, rows=len(frame), first_open=first, last_open=last,
            funding_events=len(events), missing_settlement_marks=int(events.mark_price.isna().sum()),
            chronology_conflict=chronology_conflict, statistics_eligible=usable,
            execution_rules_available=contract is not None, historical_rules_verified=False,
            historical_delisting_evidence=False, pit_status='CONDITIONAL_UNIVERSE',
            collector_errors=recorded['errors']))
        if usable:
            frame = frame.reindex(pd.date_range(first, last, freq='h'))
            bars[symbol] = frame
            events = events.rename(columns={'funding_time': 'timestamp', 'funding_rate': 'rate', 'mark_price': 'mark'})
            events['timestamp'] = pd.to_datetime(events.timestamp, utc=True)
            events = funding_events(events)
            events[['rate', 'mark']] = events[['rate', 'mark']].astype(float)
            funding[symbol] = events
            metadata[symbol] = dict(contract=contract, first_observed_open=first,
                                    onboard=onboard, current_rules_only=True)
    return ResearchPanel(bars, funding, metadata, qualification, data_version,
                         data_version['source_identity'] if data_version else None, oi)


def eligibility(panel, *, min_history_hours, liquidity_hours, min_quote_volume,
                completeness_fraction, max_assets):
    """After-close qualification using only the bar and history then observed.

    Current exchange status never decides historical admission. First observation
    is only a conditional lower bound on listing history, not PIT listing proof.
    Ties in trailing turnover are resolved by symbol, not future survival.
    """
    close = panel.field('close').sort_index().sort_index(axis=1)
    amount = panel.field('quote_volume').reindex_like(close)
    observed = close.notna() & close.gt(0) & amount.gt(0)
    history = observed.rolling(min_history_hours, min_periods=min_history_hours).sum()
    recent = observed.rolling(liquidity_hours, min_periods=liquidity_hours).mean()
    trailing = amount.rolling(liquidity_hours,
        min_periods=int(np.ceil(liquidity_hours*completeness_fraction))).sum()
    allowed = (observed & history.ge(min_history_hours * completeness_fraction)
               & recent.ge(completeness_fraction) & trailing.ge(min_quote_volume))
    ranks = trailing.where(allowed).rank(axis=1, method='first', ascending=False)
    return allowed & ranks.le(max_assets)


def settled_funding(panel, index):
    """Last settlement known strictly before each after-close decision.

    Decisions are labelled by bar open; the decision instant is one hour later.
    A settlement exactly at the next open is not assumed published before orders.
    No estimated or future actual settlement rate enters the signal.
    """
    known, cumulative = {}, {}
    decisions = pd.DatetimeIndex(index) + pd.Timedelta(hours=1)
    for symbol, events in panel.funding.items():
        events = signal_funding_events(events)
        timestamps = pd.DatetimeIndex(events.timestamp)
        locations = timestamps.searchsorted(decisions, side='left') - 1
        rates = events.rate.to_numpy()
        values = np.full(len(index), np.nan)
        sums = np.full(len(index), np.nan)
        available = locations >= 0
        values[available] = rates[locations[available]]
        sums[available] = np.cumsum(rates)[locations[available]]
        known[symbol], cumulative[symbol] = values, sums
    return (pd.DataFrame(known, index=index), pd.DataFrame(cumulative, index=index))


def funding_events(frame):
    """Validate observed event identities without assigning missing source types."""
    from factorlab.integrations.binance.market import _decimal

    frame = frame.copy()
    frame['timestamp'] = pd.to_datetime(frame['timestamp'], utc=True)
    if 'rate_type' not in frame:
        frame['rate_type'] = pd.Series(pd.NA, index=frame.index, dtype='string')
    if (~frame.rate_type.isna() & ~frame.rate_type.isin(['Regular', 'Special'])).any():
        raise ValueError('unknown funding source rate_type')
    if frame.duplicated(['timestamp', 'rate_type']).any():
        raise ValueError('duplicate funding event identity')
    for value in frame['rate']:
        _decimal(str(value))
    return frame.sort_values('timestamp', kind='stable')


def signal_funding_events(frame):
    frame = funding_events(frame)
    if frame.timestamp.duplicated().any():
        # TODO: bind vendor Regular/Special settlement economics before aggregation.
        raise ValueError('same-time funding signal aggregation requires vendor economic contract')
    return frame


def load_panel(path, definition):
    with np.load(path, allow_pickle=False) as data:
        dates = pd.to_datetime(data['timestamps'], utc=True)
        bars, funding = {}, {}
        for symbol in definition['symbols']:
            bars[symbol] = pd.DataFrame(data[f'bars_{symbol}'], index=dates,
                columns=['open', 'high', 'low', 'close', 'volume'])
            values = data[f'funding_{symbol}']
            funding[symbol] = pd.DataFrame({'timestamp':pd.to_datetime(values[:, 0].astype('int64'), unit='ms', utc=True),
                'rate':values[:, 1], 'mark':values[:, 2]})
    return bars, funding
