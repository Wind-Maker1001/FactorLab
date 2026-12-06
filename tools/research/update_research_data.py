"""Update/check immutable research data, importing receipts before downloading gaps."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys
import time
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pandas as pd
from acquire_multi_mechanism_data import ArchivedClient, RecordingClient
from factorlab.errors import DataQualityError
from factorlab.integrations.binance.client import PublicClient
from factorlab.integrations.binance.market import bars, funding, paginate, milliseconds, symbol_name
from factorlab.research.data_versions import DataVersionStore

STEP = 3_600_000


class ReusingClient:
    """Replay successful request identities before using the bounded HTTP client."""

    def __init__(self, receipts, *, max_requests, max_seconds, replay_only=False, revise=False, live=None):
        self.receipts = Path(receipts)
        self.archived = ArchivedClient(receipts)
        self.live = live if live is not None else PublicClient(retries=0, max_requests=max_requests, max_seconds=max_seconds)
        self.replay_only = replay_only
        self.revise = revise

    def get(self, endpoint, params=None, **kwargs):
        if (kwargs.get('cache') is not False and endpoint not in {'exchangeInfo', 'premiumIndex'}) or self.replay_only:
            key = (endpoint, json.dumps(dict(params or {}), sort_keys=True))
            if key in self.archived.responses and not self.revise:
                receipt = self.archived.responses[key]
                if sha256((self.receipts / receipt['raw_path']).read_bytes()).hexdigest() != receipt['sha256']:
                    raise ValueError('raw receipt digest mismatch')
                return self.archived.get(endpoint, params)
        if self.replay_only:
            raise ValueError(f'no archived successful response for {endpoint} {params}')
        if self.revise:
            kwargs['cache'] = False
        return self.live.get(endpoint, params, **kwargs)


def collect(args, store):
    start, end = milliseconds(args.start), milliseconds(args.end)
    if start % STEP or end % STEP or start >= end or end > pd.Timestamp.now(tz='UTC').floor('h').value // 1_000_000:
        raise ValueError('require increasing, completed, UTC hour-aligned boundaries')
    previous = store.manifest(args.parent) if args.parent or (store.root / 'LATEST').exists() else None
    receipts = args.receipts or store.root / 'receipts'
    receipts.mkdir(parents=True, exist_ok=True)
    from factorlab.integrations.binance.client import powershell_transport, urllib_transport
    live = PublicClient(retries=0, max_requests=args.max_requests, max_seconds=args.max_seconds,
                        transport=powershell_transport if args.http_transport == 'powershell' else urllib_transport)
    client = ReusingClient(receipts, max_requests=args.max_requests, max_seconds=args.max_seconds,
                           replay_only=args.replay_only, revise=args.revise, live=live)
    source = store.root / 'acquisitions' / uuid4().hex
    source.mkdir(parents=True)
    contracts = {s: info['contract'] for s, info in previous['symbols'].items()} if previous else {}
    rules_error = None
    if not previous and not args.replay_only:
        try:
            exchange = client.get('exchangeInfo', archive=receipts)
            contracts = {r['symbol']: r for r in exchange['symbols']}
        except DataQualityError as exc:
            rules_error = str(exc)
    report = dict(symbols={}, current_rules_error=rules_error,
                  request_coverage=dict(previous.get('request_coverage', {})) if previous else {},
                  receipt_root=str(receipts.resolve()), requested_start=start, requested_end=end,
                  source='BINANCE_USDM_PUBLIC_MAINNET', historical_rules_verified=False,
                  pit_status='CONDITIONAL_UNIVERSE', fresh_independent_oos=False)
    for value in args.symbols:
        symbol = symbol_name(value)
        directory = source / symbol
        directory.mkdir()
        contract = contracts.get(symbol)
        if contract is not None:
            (directory / 'current_rules.json').write_text(json.dumps(contract))
        info = dict(errors=[], historical_rules_verified=False, fresh_independent_oos=False)
        report['symbols'][symbol] = info
        for endpoint, dataset, column in [('klines', 'bars_1h', 'open_time'), ('fundingRate', 'funding', 'funding_time')]:
            coverage_key = f'{symbol}/{dataset}'
            covered = report['request_coverage'].get(coverage_key, [])
            if not args.revise:
                ranges = [(start, end)]
                for covered_start, covered_end in covered:
                    ranges = [(a, b) for left, right in ranges for a, b in
                              [(left, min(right, covered_start)), (max(left, covered_end), right)] if a < b]
            else:
                ranges = [(start, end)]
            recording = RecordingClient(client)
            for range_start, range_end in ranges:
                if range_start < range_end:
                    paginate(recording, endpoint, symbol=symbol, start=range_start, end=range_end,
                             archive=receipts, interval='1h' if endpoint == 'klines' else None)
            merged = []
            for left, right in sorted(covered + ranges, key=lambda interval: (interval[0], interval[1])):
                if merged and left <= merged[-1][1]:
                    merged[-1][1] = max(merged[-1][1], right)
                else:
                    merged.append([left, right])
            report['request_coverage'][coverage_key] = merged
            frame = bars(recording.rows, start, end, STEP, end) if endpoint == 'klines' else funding(recording.rows, symbol, start, end)
            frame.to_parquet(directory / (dataset + '.parquet'), index=False)
            info[dataset] = dict(rows=len(frame), requested_ranges=ranges, end_exclusive=end)
        (source / 'qualification_manifest.json').write_text(json.dumps(report))
    return source


def collect_exchange(args, store):
    from dataclasses import asdict
    from factorlab.data.exchange_history import ExchangePublicClient, discover_contract, collect_history
    start, end = milliseconds(args.start), milliseconds(args.end)
    if start % STEP or end % STEP or start >= end or end > pd.Timestamp.now(tz='UTC').floor('h').value // 1_000_000:
        raise ValueError('require increasing, completed, UTC hour-aligned boundaries')
    receipts = args.receipts or store.root / 'receipts'
    receipts.mkdir(parents=True, exist_ok=True)
    from factorlab.integrations.binance.client import powershell_transport, urllib_transport
    live = ExchangePublicClient(retries=0, max_requests=args.max_requests,
        max_seconds=args.max_seconds,
        transport=powershell_transport if args.http_transport == 'powershell' else urllib_transport)
    client = ReusingClient(receipts, max_requests=args.max_requests, max_seconds=args.max_seconds,
                           replay_only=args.replay_only, revise=args.revise, live=live)
    c, _ = discover_contract(client, args.venue, args.instrument, archive=receipts)
    directory = store.root / 'acquisitions' / uuid4().hex
    target = directory / c.instrument_id
    target.mkdir(parents=True)
    (target / 'current_rules.json').write_text(json.dumps(asdict(c)))
    previous = store.manifest(args.parent) if args.parent or (store.root / 'LATEST').exists() else None
    coverage = dict(previous.get('request_coverage', {})) if previous else {}
    info = dict(errors=[], venue=args.venue, historical_rules_verified=False)
    for dataset in ['bars_1h', 'funding']:
        key = f'{c.instrument_id}/{dataset}'
        ranges = [(start, end)]
        if not args.revise:
            for left, right in coverage.get(key, []):
                ranges = [(a, b) for lo, hi in ranges for a, b in
                          [(lo, min(hi, left)), (max(lo, right), hi)] if a < b]
        if dataset == 'bars_1h' and previous and not args.revise:
            for gap_start, gap_end in previous.get('coverage', {}).get(c.instrument_id, {}).get('gap_ranges', []):
                lo, hi = max(start, milliseconds(gap_start)), min(end, milliseconds(gap_end))
                if lo < hi:
                    ranges.append((lo, hi))
        merged_ranges = []
        for lo, hi in sorted(ranges):
            if merged_ranges and lo <= merged_ranges[-1][1]:
                merged_ranges[-1][1] = max(merged_ranges[-1][1], hi)
            else:
                merged_ranges.append([lo, hi])
        frames, states = [], []
        for lo, hi in merged_ranges:
            suffix = uuid4().hex if args.revise else f'{lo}-{hi}'
            state = store.root / 'continuations' / c.instrument_id / f'{dataset}-{suffix}.json'
            frame, status = collect_history(client, c, dataset, lo, hi, archive=receipts,
                max_pages=args.max_pages, state_path=state)
            frames.append(frame)
            states.append(status)
            if status['status'] in {'completed', 'no_data'}:
                coverage.setdefault(key, []).extend(status['coverage'])
        if frames:
            from factorlab.integrations.binance.market import deduplicate
            frame = deduplicate(pd.concat(frames, ignore_index=True),
                                ['open_time' if dataset == 'bars_1h' else 'funding_time'])
        else:
            from factorlab.data.exchange_history import normalize
            frame = normalize(c, dataset, [], start, end, end)
        frame.to_parquet(target / (dataset + '.parquet'), index=False)
        info[dataset] = dict(rows=len(frame), continuations=states)
    report = dict(symbols={c.instrument_id: info}, receipt_root=str(receipts.resolve()),
        request_coverage=coverage, source_identity=dict(provider=args.venue.upper() + '_PUBLIC',
            frequency='1h', calendar='UTC_CONTINUOUS', price_basis='RAW',
            volume_unit='BASE_ASSET_OR_NULL', quote_volume_unit=c.quote_asset,
            knowledge_time='ACQUISITION_ONLY;HISTORICAL_PUBLICATION_UNKNOWN'),
        resources=dict(http_attempts=live.attempts, response_body_bytes=live.response_bytes))
    (directory / 'qualification_manifest.json').write_text(json.dumps(report))
    return directory


def import_sec(args, store):
    from dataclasses import asdict
    from factorlab.data.sec import SECCompanyFactsAdapter
    from factorlab.data.evidence import SourceArtifact
    config = json.loads(args.sec_manifest.read_text(encoding='utf-8'))
    facts = SourceArtifact(**config['companyfacts'])
    submissions = [SourceArtifact(**entry) for entry in config.get('submissions', [])]
    originals = {key: SourceArtifact(**entry) for key, entry in config.get('originals', {}).items()}
    instances = {key: SourceArtifact(**entry) for key, entry in config.get('instances', {}).items()}
    adapter = SECCompanyFactsAdapter(facts, submissions=submissions, accession_evidence=originals,
                                    instance_evidence=instances)
    directory = store.root / 'acquisitions' / uuid4().hex
    symbols = {}
    for cik, frame in adapter.frame.groupby('cik'):
        symbol = 'SEC__' + cik
        target = directory / symbol
        target.mkdir(parents=True)
        frame.to_parquet(target / 'financial_facts.parquet', index=False)
        symbols[symbol] = dict(rows=len(frame), original_evidence_rows=int(frame.historical_evidence.sum()),
                               source_artifact=asdict(facts))
    # VersionStore archives the exact raw artifacts as well as the normalized rows.
    receipts = directory / 'receipts'
    requests = receipts / 'requests'
    requests.mkdir(parents=True)
    for artifact in [facts, *submissions, *originals.values(), *instances.values()]:
        receipt = dict(status=200, endpoint=artifact.locator, params={},
            acquired_at=artifact.acquired_at, sha256=artifact.sha256,
            raw_path=str(Path(artifact.path).resolve()))
        (requests / (artifact.sha256 + '.json')).write_text(json.dumps(receipt))
    report = dict(datasets=['financial_facts'], symbols=symbols, receipt_root=str(receipts.resolve()),
                  resources=config.get('resources', {}),
                  source_identity=dict(provider='SEC_EDGAR', frequency='FILING', calendar='FISCAL_PERIOD',
                      knowledge_time='PER_ACCESSION_ORIGINAL_EVIDENCE'))
    (directory / 'qualification_manifest.json').write_text(json.dumps(report))
    return directory


def collect_sec(args, store):
    if args.replay_only:
        if args.revise:
            raise ValueError('--replay-only and --revise are incompatible for SEC acquisition')
        args.sec_manifest = store.root / 'sec-input.json'
        config = json.loads(args.sec_manifest.read_text(encoding='utf-8'))
        if str(int(config['companyfacts']['locator'].rsplit('CIK', 1)[1][:-5])) != str(int(args.sec_cik)):
            raise ValueError('SEC replay manifest CIK mismatch')
        return import_sec(args, store)
    from dataclasses import asdict
    from factorlab.data.sec_client import SECPublicClient
    from factorlab.data.evidence import SourceArtifact
    cik = str(int(args.sec_cik)).zfill(10)
    receipts = args.receipts or store.root / 'receipts'
    client = SECPublicClient(budget_root=store.root.parent / 'sec-http-budget',
                            max_requests=args.max_requests, max_seconds=args.max_seconds)

    def acquire(url):
        data = client.get(url, archive=receipts, cache=not args.revise)
        # Request receipts bind the exact received bytes; never reserialize facts.
        candidates = [json.loads(p.read_text()) for p in (receipts / 'requests').glob('*.json')]
        receipt = max((r for r in candidates if r['url'] == url and r['status'] == 200),
                      key=lambda r: r['acquired_at'])
        path = receipts / receipt['raw_path']
        artifact = SourceArtifact(str(path.resolve()), receipt['sha256'], path.stat().st_size,
                                  'SEC_EDGAR', receipt['acquired_at'], url)
        return data, artifact

    data, facts = acquire(f'https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json')
    submissions, submission = acquire(f'https://data.sec.gov/submissions/CIK{cik}.json')
    events = {}
    for concepts in data['facts'].values():
        for concept in concepts.values():
            for observations in concept['units'].values():
                for observation in observations:
                    if observation.get('form') in {'10-K', '10-K/A', '10-Q', '10-Q/A'}:
                        events.setdefault(observation['accn'], []).append(observation)
    amended = sorted((a for a, rows in events.items() if rows[0]['form'].endswith('/A')))
    originals, instances = {}, {}
    if amended:
        amendment = amended[0]
        row = events[amendment][0]
        candidates = [a for a, rows in events.items() if a < amendment
                      and rows[0]['form'] == row['form'][:-2]
                      and any(f.get('end') == row.get('end') for f in rows)]
        selected = ([max(candidates)] if candidates else []) + [amendment]
        for accession in selected:
            plain = accession.replace('-', '')
            raw, artifact = acquire(f'https://www.sec.gov/Archives/edgar/data/{int(cik)}/{plain}/{accession}.txt')
            originals[accession] = asdict(artifact)
            import re
            documents = re.findall(r'<DOCUMENT>(.*?)</DOCUMENT>', raw.decode('utf-8-sig'), re.S)
            for document in documents:
                if re.search(r'<TYPE>\s*EX-101\.INS\s*(?:\r?\n|<)', document):
                    filename = re.search(r'<FILENAME>\s*([^\r\n<>]+)', document)[1].strip()
                    _, instance = acquire(f'https://www.sec.gov/Archives/edgar/data/{int(cik)}/{plain}/{filename}')
                    instances[accession] = asdict(instance)
    config = dict(companyfacts=asdict(facts), submissions=[asdict(submission)], originals=originals, instances=instances,
                  resources=dict(http_attempts=client.attempts, response_body_bytes=client.response_bytes),
                  selection='FIRST_AMENDMENT_IN_CURRENT_COMPANYFACTS;NOT_COMPLETE_FILING_HISTORY')
    config_path = store.root / 'sec-input.json'
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(json.dumps(config))
    args.sec_manifest = config_path
    return import_sec(args, store)


def probe(args):
    """Bounded capabilities and response sizes, never a universe-wide acquisition."""
    from dataclasses import asdict
    import time
    from factorlab.data.exchange_history import (
        ExchangePublicClient, discover_contract, probe_open_interest, _request, _rows)
    live = ExchangePublicClient(retries=0, max_requests=args.max_requests,
                                max_seconds=args.max_seconds, timeout=15)
    archive = args.root / 'probes' / uuid4().hex
    archive.mkdir(parents=True)
    report = dict(venue=args.venue, symbol=args.instrument, receipt_root=str(archive.resolve()),
                  requests=[], probe_start=args.start, probe_end=args.end)
    cpu, wall = time.process_time(), time.monotonic()
    try:
        contract, metadata = discover_contract(live, args.venue, args.instrument, archive=archive)
        report['contract'] = asdict(contract)
        report['requests'].append(metadata)
        for dataset in ['bars_1h', 'funding']:
            endpoint, params = _request(contract, dataset,
                1 if args.venue == 'bitget' and dataset == 'funding' else milliseconds(args.end),
                milliseconds(args.start))
            try:
                result = live.get(endpoint, params, archive=archive)
                rows = _rows(contract, result)
                report['requests'].append(dict(dataset=dataset, endpoint=endpoint, params=params,
                    status='observed' if rows else 'empty_response', rows=len(rows),
                    first_sample=rows[0] if rows else None, last_sample=rows[-1] if rows else None,
                    qualification='SINGLE_PAGE_ONLY;NOT_CONTINUOUS_COVERAGE'))
            except (DataQualityError, ValueError) as exc:
                report['requests'].append(dict(dataset=dataset, endpoint=endpoint, params=params,
                                               status='request_failed', error=str(exc)))
        try:
            report['open_interest'] = probe_open_interest(live, contract, archive=archive)
        except (DataQualityError, ValueError) as exc:
            report['open_interest'] = dict(status='request_failed', error=str(exc))
    except (DataQualityError, ValueError) as exc:
        report['discovery'] = dict(status='request_failed', error=str(exc))
    report['resources'] = dict(cpu_seconds=time.process_time()-cpu, wall_seconds=time.monotonic()-wall,
        http_attempts=live.attempts, response_body_bytes=live.response_bytes,
        status_counts=live.status_counts)
    (archive / 'probe.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report, indent=2))
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    probing = commands.add_parser('probe', help='Bounded exchange capability and response-size evidence')
    probing.add_argument('--root', type=Path, required=True)
    probing.add_argument('--venue', choices=['okx', 'gate', 'bitget'], required=True)
    probing.add_argument('--instrument', required=True)
    probing.add_argument('--start', required=True)
    probing.add_argument('--end', required=True)
    probing.add_argument('--max-requests', type=int, default=4)
    probing.add_argument('--max-seconds', type=int, default=120)
    update = commands.add_parser('update')
    update.add_argument('--root', type=Path, required=True)
    inputs = update.add_mutually_exclusive_group(required=True)
    inputs.add_argument('--input', type=Path, help='Existing normalized collector root; no HTTP')
    inputs.add_argument('--collect', action='store_true', help='Acquire only missing public-mainnet history')
    inputs.add_argument('--sec-manifest', type=Path, help='Existing SEC SourceArtifact references; no HTTP')
    inputs.add_argument('--sec-cik', help='Bounded one-issuer SEC acquisition using SEC_USER_AGENT')
    update.add_argument('--venue', choices=['binance', 'okx', 'gate', 'bitget'], default='binance')
    update.add_argument('--instrument', help='Explicit venue contract identifier')
    update.add_argument('--max-pages', type=int, default=100)
    update.add_argument('--http-transport', choices=['urllib', 'powershell'], default='urllib')
    update.add_argument('--parent')
    update.add_argument('--symbols', nargs='+', default=['BTCUSDT', 'ETHUSDT'])
    update.add_argument('--start')
    update.add_argument('--end')
    update.add_argument('--receipts', type=Path, help='Existing receipt archive to replay before HTTP')
    update.add_argument('--replay-only', action='store_true')
    update.add_argument('--revise', action='store_true', help='Reacquire requested interval to upsert corrections')
    update.add_argument('--max-requests', type=int, default=100)
    update.add_argument('--max-seconds', type=int, default=300)
    check = commands.add_parser('check')
    check.add_argument('--root', type=Path, required=True)
    check.add_argument('--version')
    args = parser.parse_args(argv)
    if args.command == 'probe':
        return probe(args)
    cpu_started, wall_started = time.process_time(), time.monotonic()
    store = DataVersionStore(args.root)
    if args.command == 'check':
        result = store.check(args.version)
    else:
        if args.collect and (not args.start or not args.end):
            parser.error('--collect requires --start and --end')
        if args.collect and args.venue != 'binance' and not args.instrument:
            parser.error('exchange collection requires --instrument')
        source = (collect_exchange(args, store) if args.venue != 'binance' else collect(args, store)) if args.collect else (
            collect_sec(args, store) if args.sec_cik else import_sec(args, store) if args.sec_manifest else args.input)
        previous = store.manifest(args.parent) if args.collect and (args.parent or (store.root / 'LATEST').exists()) else None
        report = json.loads((source / 'qualification_manifest.json').read_text())
        unchanged = (previous is not None and not args.revise
                     and report['request_coverage'] == previous.get('request_coverage')
                     and all(not info[d]['rows'] for info in report['symbols'].values() for d in ['bars_1h', 'funding']))
        result = previous if unchanged else store.update(source, parent=args.parent)
    if args.command == 'update':
        if sys.platform == 'win32':
            import psutil
            peak_rss = psutil.Process().memory_info().peak_wset
        else:
            import resource
            peak_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            if sys.platform != 'darwin':
                peak_rss *= 1024
        measurement = dict(cpu_seconds=time.process_time()-cpu_started,
            wall_seconds=time.monotonic()-wall_started,
            peak_rss_bytes=peak_rss,
            peak_scope='PROCESS_LIFETIME',
            normalized_source=str(source.resolve()),
            network=report.get('resources', {}), version_id=result['version_id'])
        (source / 'resources.json').write_text(json.dumps(measurement))
    print(json.dumps({key: result[key] for key in ['version_id', 'parent_version', 'change_kind', 'changed_from']}))
    return result


if __name__ == '__main__':
    main()
