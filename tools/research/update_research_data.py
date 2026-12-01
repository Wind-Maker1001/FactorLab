"""Update/check immutable research data, importing receipts before downloading gaps."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys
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

    def __init__(self, receipts, *, max_requests, max_seconds, replay_only=False, revise=False):
        self.receipts = Path(receipts)
        self.archived = ArchivedClient(receipts)
        self.live = PublicClient(retries=0, max_requests=max_requests, max_seconds=max_seconds)
        self.replay_only = replay_only
        self.revise = revise

    def get(self, endpoint, params=None, **kwargs):
        if endpoint not in {'exchangeInfo', 'premiumIndex'} or self.replay_only:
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
    client = ReusingClient(receipts, max_requests=args.max_requests, max_seconds=args.max_seconds,
                           replay_only=args.replay_only, revise=args.revise)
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


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    update = commands.add_parser('update')
    update.add_argument('--root', type=Path, required=True)
    inputs = update.add_mutually_exclusive_group(required=True)
    inputs.add_argument('--input', type=Path, help='Existing normalized collector root; no HTTP')
    inputs.add_argument('--collect', action='store_true', help='Acquire only missing public-mainnet history')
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
    store = DataVersionStore(args.root)
    if args.command == 'check':
        result = store.check(args.version)
    else:
        if args.collect and (not args.start or not args.end):
            parser.error('--collect requires --start and --end')
        source = collect(args, store) if args.collect else args.input
        previous = store.manifest(args.parent) if args.collect and (args.parent or (store.root / 'LATEST').exists()) else None
        report = json.loads((source / 'qualification_manifest.json').read_text())
        unchanged = (previous is not None and not args.revise
                     and report['request_coverage'] == previous.get('request_coverage')
                     and all(not info[d]['rows'] for info in report['symbols'].values() for d in ['bars_1h', 'funding']))
        result = previous if unchanged else store.update(source, parent=args.parent)
    print(json.dumps({key: result[key] for key in ['version_id', 'parent_version', 'change_kind', 'changed_from']}))
    return result


if __name__ == '__main__':
    main()
