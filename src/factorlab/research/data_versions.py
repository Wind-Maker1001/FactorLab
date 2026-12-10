"""Immutable monthly research partitions and explicit normalized-source lineage."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from uuid import uuid4

from factorlab.data.hub.contracts import QueryResult, SourceMetadata, UnsupportedQueryError


_UNSPECIFIED = object()

DEFAULT_MARKET_SOURCE = dict(provider='BINANCE_USDM_PUBLIC_MAINNET', frequency='1h', calendar='UTC_CONTINUOUS',
    availability='CLOSED_BARS;SETTLEMENT_STRICTLY_BEFORE_DECISION', pit_status='CONDITIONAL_UNIVERSE',
    price_basis='RAW_USDT', volume_unit='BASE_ASSET', quote_volume_unit='USDT',
    knowledge_time='ACQUISITION_RECEIPT_ONLY;NO_HISTORICAL_KNOWLEDGE_TIME_INFERENCE')


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), default=str)


def _digest(path):
    return sha256(Path(path).read_bytes()).hexdigest()


def read_partition(root, partition):
    """Verify only consumed immutable bytes before decoding their table."""
    import pandas as pd

    content = (Path(root) / partition['path']).read_bytes()
    if sha256(content).hexdigest() != partition['sha256']:
        raise ValueError('partition digest mismatch')
    return pd.read_parquet(BytesIO(content))


class DataVersionStore:
    """Publish copy-on-write snapshots; only incoming source files are hashed."""

    def __init__(self, root):
        self.root = Path(root)

    def _archive(self, path, digest, content=None):
        destination = self.root / 'sources' / digest
        if not destination.exists():
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(Path(path).read_bytes() if content is None else content)
        return str(destination.resolve())

    def manifest(self, version=None):
        if version is None:
            version = (self.root / 'LATEST').read_text().strip()
        if Path(version).name != version:
            raise ValueError('invalid version identifier')
        manifest = json.loads((self.root / 'versions' / (version + '.json')).read_text())
        payload = dict(manifest)
        identity = payload.pop('version_id')
        if sha256(_json(payload).encode()).hexdigest() != identity:
            raise ValueError('version manifest identity mismatch')
        return manifest

    def update(self, normalized_root, parent=None, *, expected_latest=_UNSPECIFIED):
        """Upsert observations; optionally compare the active parent under the publication lock.

        Omission is not a deletion request. ``expected_latest=None`` requires an
        empty store; omitting the argument retains explicit branch publication.
        """
        from factorlab.data.publication import publication_lock
        self.root.mkdir(parents=True, exist_ok=True)
        with publication_lock(self.root.resolve(), 'research-data'):
            if expected_latest is not _UNSPECIFIED:
                pointer = self.root / 'LATEST'
                current = pointer.read_text().strip() if pointer.exists() else None
                if current != expected_latest:
                    raise ValueError('active data version changed before publication')
            return self._update(normalized_root, parent)

    def _update(self, normalized_root, parent):
        import pandas as pd

        source = Path(normalized_root)
        qualification = json.loads((source / 'qualification_manifest.json').read_text())
        previous = self.manifest(parent) if parent or (self.root / 'LATEST').exists() else None
        request_coverage = dict(previous.get('request_coverage', {})) if previous else {}
        incoming_coverage = dict(qualification.get('request_coverage', {}))
        for symbol, info in qualification['symbols'].items():
            for dataset in ['bars_1h', 'funding']:
                if (info.get(dataset, {}).get('pagination_finished')
                        and qualification.get('requested_start_utc') and info.get('end_exclusive_utc')):
                    incoming_coverage[f'{symbol}/{dataset}'] = [[
                        int(pd.Timestamp(qualification['requested_start_utc']).value // 1_000_000),
                        int(pd.Timestamp(info['end_exclusive_utc']).value // 1_000_000)]]
        for key, ranges in incoming_coverage.items():
            merged = []
            for left, right in sorted(request_coverage.get(key, []) + ranges):
                if merged and left <= merged[-1][1]:
                    merged[-1][1] = max(merged[-1][1], right)
                else:
                    merged.append([left, right])
            request_coverage[key] = merged
        partitions = dict(previous['partitions']) if previous else {}
        bindings = dict(previous['raw_bindings']) if previous else {}
        symbols = dict(previous['symbols']) if previous else {}
        if previous:
            symbols = {symbol: {**info, 'source_identity': info.get('source_identity') or previous['source_identity']}
                       for symbol, info in symbols.items()}
        changed, revision = [], False
        for symbol, info in qualification['symbols'].items():
            if Path(symbol).name != symbol:
                raise ValueError('invalid symbol')
            rules = source / symbol / 'current_rules.json'
            prior_symbol = symbols.get(symbol, {})
            qualification_info = {**prior_symbol.get('qualification', {}), **info}
            if not (source / symbol / 'bars_1h.parquet').exists() and qualification.get('datasets'):

                qualification_info['errors'] = prior_symbol.get('qualification', {}).get('errors', []) + info.get('errors', [])
            symbols[symbol] = {'qualification': qualification_info,
                               'contract': json.loads(rules.read_text()) if rules.exists() else prior_symbol.get('contract'),
                               'source_identity': qualification.get('source_identity',
                                   prior_symbol.get('source_identity', previous.get('source_identity') if previous else DEFAULT_MARKET_SOURCE))}
            datasets = qualification.get('datasets', ['bars_1h', 'funding'])
            time_columns = {'bars_1h': 'open_time', 'funding': 'funding_time',
                            'open_interest': 'observation_time', 'onchain': 'observation_time',
                            'financial_facts': 'period_end'}
            for dataset in datasets:
                time_column = time_columns[dataset]
                path = source / symbol / (dataset + '.parquet')
                content = path.read_bytes()
                incoming = pd.read_parquet(BytesIO(content))
                incoming[time_column] = pd.to_datetime(incoming[time_column], utc=True)
                if dataset == 'open_interest':
                    from .open_interest import validate_observations
                    incoming = validate_observations(incoming, symbol)
                elif dataset == 'onchain':
                    from .onchain import validate_observations
                    incoming = validate_observations(incoming, symbol)
                if dataset == 'funding':
                    from factorlab.integrations.binance_research import _numbers
                    _numbers(incoming[['funding_rate']].astype(str), 'funding')
                    if 'rate_type' not in incoming:
                        incoming['rate_type'] = pd.Series(pd.NA, index=incoming.index, dtype='string')
                    keys = [time_column, 'rate_type']
                elif dataset == 'financial_facts':
                    from factorlab.data.sec import IDENTITY_KEYS
                    keys = [time_column, *[key for key in IDENTITY_KEYS if key != time_column]]
                    incoming[keys[1:]] = incoming[keys[1:]].fillna('')
                else:
                    keys = [time_column]
                if incoming.duplicated(keys).any():
                    raise ValueError('duplicate source identities')
                binding_key = str(path.resolve())
                digest = sha256(content).hexdigest()
                binding = {'sha256': digest, 'kind': 'normalized', 'source': str(source.resolve()),
                           'archived_path': self._archive(path, digest, content)}
                if bindings.get(binding_key) == binding:
                    continue
                bindings[binding_key] = binding
                for month, frame in incoming.groupby(incoming[time_column].dt.strftime('%Y-%m')):
                    key = f'{symbol}/{dataset}/{month}'
                    old = partitions.get(key)
                    frame = frame.set_index(keys).sort_index()
                    if old:
                        prior = read_partition(self.root, old)
                        if dataset == 'funding' and 'rate_type' not in prior:
                            prior['rate_type'] = pd.Series(pd.NA, index=prior.index, dtype='string')
                        prior = prior.set_index(keys)
                        overlap = frame.index.intersection(prior.index)
                        if dataset in {'open_interest', 'onchain'}:
                            columns = frame.columns.difference(['available_at'])
                            same = (frame.loc[overlap, columns].eq(prior.loc[overlap, columns])
                                    | (frame.loc[overlap, columns].isna() & prior.loc[overlap, columns].isna())).all(axis=1)
                            unchanged = overlap[same]
                            frame.loc[unchanged, 'available_at'] = prior.loc[unchanged, 'available_at']
                        equal = frame.loc[overlap].eq(prior.loc[overlap]) | (frame.loc[overlap].isna() & prior.loc[overlap].isna())
                        unequal = overlap[~equal.all(axis=1)]
                        added = frame.index.difference(prior.index)
                        if not len(unequal) and not len(added):
                            continue
                        prior_last = max(pd.Timestamp(p['last']) for k, p in partitions.items() if k.startswith(f'{symbol}/{dataset}/'))
                        added_times = added.get_level_values(time_column)
                        revision |= bool(len(unequal) or (len(added) and added_times.min() <= prior_last))
                        changed.extend(unequal.get_level_values(time_column).tolist() + added_times.tolist())
                        frame = pd.concat([prior.loc[~prior.index.isin(frame.index)], frame]).sort_index()
                    else:
                        prior_parts = [p for k, p in partitions.items() if k.startswith(f'{symbol}/{dataset}/')]
                        times = frame.index.get_level_values(time_column)
                        revision |= bool(prior_parts and times.min() <= max(pd.Timestamp(p['last']) for p in prior_parts))
                        changed.extend(times.tolist())
                    directory = self.root / 'objects'
                    directory.mkdir(parents=True, exist_ok=True)
                    temporary = directory / (uuid4().hex + '.parquet')
                    frame.reset_index().to_parquet(temporary, index=False)
                    digest = _digest(temporary)
                    destination = directory / (digest + '.parquet')
                    if destination.exists():
                        temporary.unlink()
                    else:
                        temporary.rename(destination)
                    gaps = []
                    if dataset in {'bars_1h', 'open_interest', 'onchain'}:
                        expected = pd.date_range(frame.index.min(), frame.index.max(),
                            freq={'bars_1h': 'h', 'open_interest': '5min', 'onchain': 'D'}[dataset])
                        gaps = [t.isoformat() for t in expected.difference(frame.index)]
                    times = frame.index.get_level_values(time_column)
                    partitions[key] = dict(path='objects/' + destination.name, sha256=digest,
                        fields=list(frame.reset_index().columns),
                        frequency={'bars_1h': '1h', 'open_interest': '5min',
                                   'onchain': '1d'}.get(dataset),
                        rows=len(frame), first=times.min().isoformat(), last=times.max().isoformat(),
                        gaps=gaps, coverage={'bars_1h': 'OBSERVED_HOURLY_NO_FILL',
                            'funding': 'OBSERVED_SETTLEMENTS_NO_ASSUMED_SCHEDULE',
                            'open_interest': 'OBSERVED_5MIN_NO_FILL;KNOWLEDGE_AT_ACQUISITION',
                            'onchain': 'OBSERVED_DAILY_SNAPSHOT_NO_FILL;KNOWLEDGE_AT_ACQUISITION',
                            'financial_facts': 'ACCESSION_FACTS;SEE_ROW_HISTORICAL_EVIDENCE'}[dataset])
        receipts = Path(qualification.get('receipt_root', source / 'receipts'))
        for receipt_path in (receipts / 'requests').glob('*.json'):
            receipt = json.loads(receipt_path.read_text())
            receipt_key = str(receipt_path.resolve())
            digest = _digest(receipt_path)
            if receipt_key in bindings and bindings[receipt_key]['sha256'] == digest:
                continue
            binding = dict(kind='receipt', sha256=digest,
                archived_path=self._archive(receipt_path, digest), status=receipt['status'],
                error=receipt.get('error'), endpoint=receipt['endpoint'], params=receipt['params'])
            if receipt.get('raw_path') is not None:
                raw = receipts / receipt['raw_path']
                if _digest(raw) != receipt['sha256']:
                    raise ValueError('raw receipt digest mismatch')
                binding.update(raw_path=self._archive(raw, receipt['sha256']), raw_sha256=receipt['sha256'])
            bindings[receipt_key] = binding
        coverage = {}
        for symbol in symbols:
            pieces = sorted((p for k, p in partitions.items() if k.startswith(f'{symbol}/bars_1h/')), key=lambda p: p['first'])
            if not pieces:
                continue
            missing = [pd.Timestamp(t) for p in pieces for t in p['gaps']]
            for left, right in zip(pieces, pieces[1:]):
                missing.extend(pd.date_range(pd.Timestamp(left['last']) + pd.Timedelta(hours=1),
                                             pd.Timestamp(right['first']) - pd.Timedelta(hours=1), freq='h'))
            ranges = []
            for timestamp in sorted(missing):
                end = timestamp + pd.Timedelta(hours=1)
                if ranges and ranges[-1][1] == timestamp.isoformat():
                    ranges[-1][1] = end.isoformat()
                else:
                    ranges.append([timestamp.isoformat(), end.isoformat()])
            coverage[symbol] = dict(first=pieces[0]['first'], last=pieces[-1]['last'],
                observed_hours=sum(p['rows'] for p in pieces), missing_hours=len(missing), gap_ranges=ranges,
                scope='FIRST_THROUGH_LAST_OBSERVED;NOT_LISTING_HISTORY', funding='OBSERVED_EVENTS_ONLY')
        payload = dict(schema_version=1, parent_version=previous['version_id'] if previous else None,
            change_kind=('revision' if revision else 'append') if previous else 'initial',
            changed_from=min(changed).isoformat() if changed else None,
            source_identity=DEFAULT_MARKET_SOURCE,
            partitions=partitions, coverage=coverage, raw_bindings=bindings, symbols=symbols,
            provenance_status='RECEIPTS_PRESENT_NOT_ROW_LEVEL_BINDING' if any(b['kind'] == 'receipt' for b in bindings.values()) else 'NORMALIZED_ONLY_RAW_UNVERIFIED',
            request_coverage=request_coverage)
        if qualification.get('source_identity'):
            payload['source_identity'] = qualification['source_identity']
        elif previous:
            payload['source_identity'] = previous['source_identity']
        providers = {info['source_identity']['provider'] for info in symbols.values()
                     if info.get('source_identity')}
        if len(providers) > 1:
            payload['source_identity'] = dict(provider='MULTIPLE_EXPLICIT_SOURCES',
                calendar='PER_INSTRUMENT', knowledge_time='PER_INSTRUMENT')
        if any('/financial_facts/' in key for key in partitions):
            payload.setdefault('dataset_sources', {})['financial_facts'] = dict(
                provider='SEC_EDGAR', knowledge_time='PER_ACCESSION_EVIDENCE',
                precision='EXACT_VALUE_TEXT', identity='CIK_ACCESSION_CONCEPT_UNIT_PERIOD_CONTEXT')
        oi_coverage = {}
        for symbol in symbols:
            pieces = [part for key, part in partitions.items() if key.startswith(f'{symbol}/open_interest/')]
            if pieces:
                first, last = min(p['first'] for p in pieces), max(p['last'] for p in pieces)
                count = sum(p['rows'] for p in pieces)
                expected = int((pd.Timestamp(last) - pd.Timestamp(first)) / pd.Timedelta(minutes=5)) + 1
                oi_coverage[symbol] = dict(first=first, last=last, observed_rows=count,
                    missing_rows=expected-count, scope='FIRST_THROUGH_LAST_OBSERVED;NOT_LISTING_HISTORY')
        if oi_coverage:
            payload['open_interest_coverage'] = oi_coverage
            payload.setdefault('dataset_sources', {})['open_interest'] = dict(provider='BINANCE_VISION_USDM_METRICS',
                frequency='5min', knowledge_time='FIRST_ACQUISITION;HISTORICAL_PUBLICATION_UNKNOWN',
                unit='BASE_ASSET', notional_unit='USDT', license='BINANCE_VISION_NONCOMMERCIAL_DATASET_TERMS')
        if any('/onchain/' in key for key in partitions):
            from .onchain import METRICS
            payload.setdefault('dataset_sources', {})['onchain'] = dict(
                provider='COINMETRICS_COMMUNITY_SNAPSHOT', frequency='1d', metric_units=METRICS,
                knowledge_time='FIRST_LOCAL_ACQUISITION;HISTORICAL_PUBLICATION_UNKNOWN',
                license='COINMETRICS_COMMUNITY_DATA_CC_BY_NC_4_0')
        if payload.get('dataset_sources') and not any(
                key.split('/')[1] in {'bars_1h', 'funding'} for key in partitions):
            payload['source_identity'] = dict(provider='OBSERVATION_SNAPSHOTS', frequency='PER_DATASET',
                calendar='UTC_CONTINUOUS', knowledge_time='ACQUISITION_ONLY',
                availability='SEE_DATASET_SOURCES', pit_status='HISTORICAL_PUBLICATION_UNKNOWN')
        if previous and not changed and bindings == previous['raw_bindings'] and symbols == previous['symbols'] and coverage == previous.get('coverage') and payload['request_coverage'] == previous.get('request_coverage'):
            return previous
        identity = sha256(_json(payload).encode()).hexdigest()
        manifest = dict(payload, version_id=identity)
        versions = self.root / 'versions'
        versions.mkdir(parents=True, exist_ok=True)
        manifest_path = versions / (identity + '.json')
        if not manifest_path.exists():
            temporary = versions / (uuid4().hex + '.tmp')
            temporary.write_text(_json(manifest), encoding='utf-8')
            temporary.replace(manifest_path)
        latest = self.root / ('LATEST.' + uuid4().hex)
        latest.write_text(identity, encoding='utf-8')
        latest.replace(self.root / 'LATEST')
        return manifest

    def check(self, version=None):
        """Verify the selected snapshot's partitions and bound receipts, not the warehouse."""
        manifest = self.manifest(version)
        for part in manifest['partitions'].values():
            if _digest(self.root / part['path']) != part['sha256']:
                raise ValueError('partition digest mismatch')
        for path, binding in manifest['raw_bindings'].items():
            if _digest(binding.get('archived_path', path)) != binding['sha256']:
                raise ValueError('source binding digest mismatch')
            if binding['kind'] == 'receipt' and 'raw_path' in binding and _digest(binding['raw_path']) != binding['raw_sha256']:
                raise ValueError('raw receipt digest mismatch')
        return manifest


class ResearchDataAdapter:
    """Expose observed bars and settlements without inventing missing observations."""

    capabilities = frozenset({'hourly_bars', 'funding_rates', 'open_interest', 'onchain_metrics', 'financial_facts'})

    def __init__(self, root, version=None):
        self.root = Path(root)
        self.manifest = DataVersionStore(root).manifest(version)

    def _observations(self, dataset, symbol, start, end, knowledge_as_of):
        import pandas as pd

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
        import pandas as pd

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
