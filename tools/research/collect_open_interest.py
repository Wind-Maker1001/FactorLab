"""Collect a bounded Binance Vision OI window into the existing research version store."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
import pandas as pd
from factorlab.integrations.binance.market import symbol_name
from factorlab.research.data_versions import DataVersionStore
from factorlab.research.open_interest import COLUMNS, MetricsArchive, coverage


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--symbols', nargs='+', required=True)
    parser.add_argument('--start', required=True)
    parser.add_argument('--end', required=True)
    parser.add_argument('--workers', type=int, default=4)
    parser.add_argument('--revise', action='store_true')
    parser.add_argument('--timeout', type=float, default=30)
    args = parser.parse_args()
    start, end = pd.Timestamp(args.start, tz='UTC'), pd.Timestamp(args.end, tz='UTC')
    symbols = [symbol_name(value) for value in args.symbols]
    if (args.timeout <= 0 or not 1 <= args.workers <= 8 or len(symbols) != len(set(symbols))
            or start != start.normalize() or end != end.normalize() or start >= end
            or end > pd.Timestamp.now(tz='UTC').normalize()):
        parser.error('require unique symbols, completed increasing UTC dates and 1..8 workers')
    source = args.root / 'acquisitions' / uuid4().hex
    source.mkdir(parents=True)
    receipts = args.root / 'oi-receipts'
    archive = MetricsArchive(receipts, timeout=args.timeout)
    report = dict(symbols={}, datasets=['open_interest'], receipt_root=str(receipts.resolve()),
        source='BINANCE_VISION_USDM_METRICS', requested_start_utc=start.isoformat(),
        requested_end_utc=end.isoformat(), knowledge_time='FIRST_ACQUISITION_ONLY',
        license='BINANCE_VISION_DATASET_TERMS;NONCOMMERCIAL_RESEARCH_ONLY')
    days = pd.date_range(start, end, freq='D', inclusive='left').strftime('%Y-%m-%d')
    for symbol in symbols:
        with ThreadPoolExecutor(args.workers) as executor:
            results = list(executor.map(lambda day: archive.day(symbol, day, revise=args.revise), days))
        frames = [frame for frame, _ in results if len(frame)]
        frame = (pd.concat(frames, ignore_index=True).sort_values('observation_time')
                 if frames else pd.DataFrame(columns=COLUMNS))
        directory = source / symbol
        directory.mkdir()
        frame.to_parquet(directory / 'open_interest.parquet', index=False)
        report['symbols'][symbol] = dict(errors=[], open_interest={**coverage(frame, start, end),
            'unavailable_days': [receipt['params']['day'] for _, receipt in results if receipt['status'] == 404]})
        (source / 'qualification_manifest.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
        print(json.dumps({'symbol': symbol, **report['symbols'][symbol]}, default=str), flush=True)
    (source / 'qualification_manifest.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    manifest = DataVersionStore(args.root).update(source)
    print(json.dumps({'version_id': manifest['version_id'], 'source': str(source)}), flush=True)


if __name__ == '__main__':
    main()
