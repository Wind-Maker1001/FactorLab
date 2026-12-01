"""Acquire the fixed P16 cash-and-carry spot survey without computing outcomes."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))

from factorlab.dataset.identity import file_hash
from factorlab.integrations.binance.client import SpotPublicClient, powershell_transport, urllib_transport
from factorlab.integrations.binance.market import bars, completeness, paginate, window
from factorlab.research.automatic import write_json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--allow-network', action='store_true', required=True)
    parser.add_argument('--transport', choices=['urllib', 'powershell'], default='urllib')
    args = parser.parse_args()
    config = json.loads(args.config.read_text(encoding='utf-8'))
    root = Path(__file__).resolve().parents[2]
    original = json.loads((root / config['original_config']).read_text(encoding='utf-8'))
    start, end, step = window(original['data']['start'], original['data']['end'], '1h')
    args.output.mkdir(parents=True, exist_ok=True)
    survey_path = args.output / 'survey.json'
    if survey_path.exists():
        survey = json.loads(survey_path.read_text(encoding='utf-8'))
        if (survey['protocol_sha256'] != file_hash(args.config)
                or survey['start_ms'] != start or survey['end_exclusive_ms'] != end):
            raise ValueError('existing spot survey has a different frozen scope')
    transport = powershell_transport if args.transport == 'powershell' else urllib_transport
    client = SpotPublicClient(transport=transport, retries=0, max_requests=2000, max_seconds=7200)
    metadata_path = args.output / 'spot-metadata.json'
    if metadata_path.exists():
        metadata = json.loads(metadata_path.read_text(encoding='utf-8'))
    else:
        metadata = client.get('exchangeInfo', archive=args.output / 'metadata')
        write_json(metadata_path, metadata)
    contracts = {row['symbol']: row for row in metadata['symbols']}
    cutoff = int(datetime.now(timezone.utc).timestamp() * 1000)
    write_json(args.output / 'survey.json', dict(
        study='P16-R01', protocol_sha256=file_hash(args.config), start_ms=start,
        end_exclusive_ms=end, symbols=original['data']['symbols'],
        universe='ORIGINAL_NAMED_CRYPTO_SURVEY_NOT_HISTORICAL_LISTING_INVENTORY',
        outcomes_computed=False))
    coverage = []
    for symbol in original['data']['symbols']:
        if symbol not in contracts:
            coverage.append(dict(symbol=symbol, status='NO_CURRENT_SPOT_METADATA'))
            write_json(args.output / 'coverage.json', coverage)
            continue
        destination = args.output / symbol
        destination.mkdir(exist_ok=True)
        write_json(destination / 'current_rules.json', contracts[symbol])
        rows = paginate(client, 'klines', symbol=symbol, start=start, end=end,
                        archive=destination, interval='1h', kline_limit=client.kline_limit)
        rejected = [row for row in rows if int(row[0]) % step
                    or int(row[6]) != int(row[0]) + step - 1]
        write_json(destination / 'rejected-candles.json', dict(
            reason='NONSTANDARD_INTERVAL_NOT_AN_EXECUTABLE_COMPLETE_HOURLY_BAR', rows=rejected))
        rejected_opens = {int(row[0]) for row in rejected}
        frame = bars([row for row in rows if int(row[0]) not in rejected_opens],
                     start, end, step, cutoff)
        frame.to_parquet(destination / 'bars_1h.parquet', index=False)
        integrity = completeness(frame, start, end, step, cutoff, start)
        coverage.append(dict(symbol=symbol, status='ACQUIRED', observed_hours=len(frame),
                             bars_sha256=file_hash(destination / 'bars_1h.parquet'),
                             integrity=integrity))
        write_json(args.output / 'coverage.json', coverage)
        print(json.dumps(dict(symbol=symbol, observed_hours=len(frame))), flush=True)


if __name__ == '__main__':
    main()
