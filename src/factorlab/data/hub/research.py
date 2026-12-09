"""Daily-window access to pinned, immutable hourly research partitions."""
from pathlib import Path

import pandas as pd

from factorlab.research.data_versions import DataVersionStore, read_partition
from .contracts import QueryResult, SourceMetadata, UnsupportedQueryError


class ResearchDataAdapter:
    """Expose observed bars and settlements without inventing missing observations."""

    capabilities = frozenset({'hourly_bars', 'funding_rates', 'open_interest', 'onchain_metrics', 'financial_facts'})

    def __init__(self, root, version=None):
        self.root = Path(root)
        self.manifest = DataVersionStore(root).manifest(version)

    def _observations(self, dataset, symbol, start, end, knowledge_as_of):
        if dataset == 'open_interest':
            from factorlab.research.open_interest import COLUMNS, SOURCE
            units = {'open_interest': 'BASE_ASSET', 'open_interest_notional': 'USDT'}
            coverage = 'OBSERVED_5MIN_NO_FILL'
            license_id = 'BINANCE_VISION_NONCOMMERCIAL_DATASET_TERMS'
        else:
            from factorlab.research.onchain import COLUMNS, SOURCE, METRICS
            units, coverage = METRICS, 'OBSERVED_DAILY_SNAPSHOT_NO_FILL'
            license_id = 'COINMETRICS_COMMUNITY_DATA_CC_BY_NC_4_0'
        lo = pd.Timestamp(start, tz='UTC')
        hi = pd.Timestamp(end, tz='UTC') + pd.Timedelta(days=1)
        frames = [read_partition(self.root, part)
                  for key, part in sorted(self.manifest['partitions'].items())
                  if key.startswith(f'{symbol}/{dataset}/')
                  and pd.Timestamp(part['first']) < hi and pd.Timestamp(part['last']) >= lo]
        frame = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=COLUMNS)
        for column in ['observation_time', 'available_at']:
            frame[column] = pd.to_datetime(frame[column], utc=True)
        frame = frame.loc[frame.observation_time.ge(lo) & frame.observation_time.lt(hi)]
        if knowledge_as_of is not None:
            cutoff = pd.Timestamp(knowledge_as_of)
            if cutoff.tzinfo is None:
                raise ValueError('knowledge_as_of must be timezone-aware')
            frame = frame.loc[frame.available_at.lt(cutoff) & frame.observation_time.lt(cutoff)]
        return QueryResult(frame.sort_values('observation_time').reset_index(drop=True), SourceMetadata(
            source_id=SOURCE, data_version=self.manifest['version_id'],
            calendar_id='UTC_CONTINUOUS', calendar_kind='UTC_CONTINUOUS',
            coverage=coverage,
            time_fields={'observation_time': 'UTC_SOURCE_OBSERVATION',
                         'available_at': 'FIRST_ACQUISITION;NOT_HISTORICAL_PUBLICATION'},
            provenance={'parent_version': self.manifest['parent_version'],
                        'license': license_id},
            field_semantics={name: {'unit': unit} for name, unit in units.items()},
            evidence_status=('ACQUISITION_KNOWLEDGE_ONLY', 'HISTORICAL_PUBLICATION_UNKNOWN')))

    def read(self, kind, *, symbol, security_id, start, end, knowledge_as_of):
        if kind == 'financial_facts':
            from factorlab.data.sec import COLUMNS, IDENTITY_KEYS, select_facts
            if symbol is not None or security_id is None:
                raise UnsupportedQueryError('financial facts require a CIK security_id')
            storage_symbol = 'SEC__' + str(int(security_id)).zfill(10)
            frames = [read_partition(self.root, part)
                      for key, part in sorted(self.manifest['partitions'].items())
                      if key.startswith(f'{storage_symbol}/financial_facts/')
                      and pd.Timestamp(part['first']).date() <= pd.Timestamp(end).date()
                      and pd.Timestamp(part['last']).date() >= pd.Timestamp(start).date()]
            frame = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=COLUMNS)
            frame['period_end'] = pd.to_datetime(frame.period_end).dt.strftime('%Y-%m-%d')
            frame = select_facts(frame, security_id=security_id, start=start, end=end,
                                 knowledge_as_of=knowledge_as_of)
            return QueryResult(frame, SourceMetadata(
                source_id='SEC_EDGAR', data_version=self.manifest['version_id'],
                coverage='ACCESSION_FACTS_NO_FILL', identity_keys=IDENTITY_KEYS,
                time_fields={'accepted_at': 'SEC_FILING_ACCEPTANCE_UTC',
                             'period_end': 'FISCAL_PERIOD_END_NOT_AVAILABILITY'},
                provenance={'parent_version': self.manifest['parent_version']},
                evidence_status=('ACCESSION_EVIDENCE_FILTERED',) if knowledge_as_of else
                                ('RETROSPECTIVE', 'PIT_UNVERIFIED')))
        if kind not in self.capabilities or security_id is not None:
            raise UnsupportedQueryError('unsupported research data query')
        if kind in {'open_interest', 'onchain_metrics'}:
            dataset = 'open_interest' if kind == 'open_interest' else 'onchain'
            return self._observations(dataset, symbol, start, end, knowledge_as_of)
        if knowledge_as_of is not None:
            raise UnsupportedQueryError('research acquisition receipts do not establish historical knowledge')
        dataset, column = ('bars_1h', 'open_time') if kind == 'hourly_bars' else ('funding', 'funding_time')
        lo = pd.Timestamp(start, tz='UTC')
        hi = pd.Timestamp(end, tz='UTC') + pd.Timedelta(days=1)
        frames = [read_partition(self.root, part)
                  for key, part in sorted(self.manifest['partitions'].items())
                  if key.startswith(f'{symbol}/{dataset}/')
                  and pd.Timestamp(part['first']) < hi and pd.Timestamp(part['last']) >= lo]
        columns = (['open_time', 'open', 'high', 'low', 'close', 'volume', 'quote_volume',
                    'taker_buy_volume', 'taker_buy_quote_volume'] if dataset == 'bars_1h'
                   else ['funding_time', 'funding_rate', 'mark_price', 'rate_type'])
        frame = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=columns)
        frame[column] = pd.to_datetime(frame[column], utc=True)
        if dataset == 'funding':
            from factorlab.integrations.binance_research import _numbers
            _numbers(frame[['funding_rate']].astype(str), 'funding')
            if 'rate_type' not in frame:
                frame['rate_type'] = pd.Series(pd.NA, index=frame.index, dtype='string')
        frame = frame.loc[frame[column].ge(lo) & frame[column].lt(hi)].sort_values(column).reset_index(drop=True)
        frame.insert(0, 'symbol', symbol)
        identity = self.manifest['symbols'].get(symbol, {}).get('source_identity') or self.manifest['source_identity']
        quote_unit = identity.get('quote_volume_unit', 'USDT')
        return QueryResult(frame, SourceMetadata(
            source_id=identity['provider'], data_version=self.manifest['version_id'],
            calendar_id=identity['calendar'], calendar_kind='UTC_CONTINUOUS',
            coverage='OBSERVED_ONLY_NO_FILL',
            identity_keys=('symbol', column, 'rate_type') if dataset == 'funding' else ('symbol', column),
            time_fields={column: 'UTC_BAR_OPEN' if dataset == 'bars_1h' else 'UTC_ACTUAL_SETTLEMENT',
                         'knowledge_time': 'UNKNOWN'},
            provenance={'source_identity': identity, 'parent_version': self.manifest['parent_version'],
                        'provenance_status': self.manifest.get('provenance_status', 'UNKNOWN'),
                        'qualification': self.manifest['symbols'].get(symbol, {}).get('qualification')},
            field_semantics={'open': {'price_basis': 'RAW', 'unit': quote_unit},
                             'high': {'price_basis': 'RAW', 'unit': quote_unit},
                             'low': {'price_basis': 'RAW', 'unit': quote_unit},
                             'close': {'price_basis': 'RAW', 'unit': quote_unit},
                             'mark_price': {'price_basis': 'RAW_SETTLEMENT_MARK', 'unit': quote_unit},
                             'volume': {'unit': 'BASE_ASSET'}, 'quote_volume': {'unit': quote_unit},
                             'funding_rate': {'unit': 'FRACTION_PER_OBSERVED_SETTLEMENT'}}))
