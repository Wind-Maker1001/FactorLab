"""Acquire contract-native equity history and qualify breadth, without outcomes."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

import pandas as pd

from factorlab.integrations.binance.client import PublicClient, powershell_transport, urllib_transport
from factorlab.integrations.binance.collector import Collector
from factorlab.integrations.binance.market import utc, window
from factorlab.integrations.binance.store import Reader
from factorlab.research.cross_sectional_data import ResearchPanel, eligibility


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--allow-network', action='store_true', required=True)
    parser.add_argument('--start', required=True)
    parser.add_argument('--end', required=True, help='exclusive completed UTC hour')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--eligibility-config', type=Path, required=True)
    parser.add_argument('--timeout', type=int, default=30)
    parser.add_argument('--transport', choices=['urllib', 'powershell'], default='urllib')
    args = parser.parse_args()
    transport = powershell_transport if args.transport == 'powershell' else urllib_transport
    start_ms, end_ms, _ = window(args.start, args.end, '1h')
    if utc(args.end) > pd.Timestamp.now(tz='UTC').floor('h'):
        raise ValueError('end must exclude the current unclosed hour')
    settings = json.loads(args.eligibility_config.read_text(encoding='utf-8'))['universe']
    keys = ('min_history_hours', 'liquidity_hours', 'min_quote_volume',
            'completeness_fraction', 'max_assets')
    settings = {key: settings[key] for key in keys}
    scope = dict(start_ms=start_ms, end_ms=end_ms, interval='1h',
                 classification='EQUITY', quote_asset='USDT', margin_asset='USDT',
                 eligibility=settings, outcomes_computed=False)
    root = args.output.resolve()
    root.mkdir(parents=True, exist_ok=True)
    binding_path = root / 'acquisition.json'
    if binding_path.exists():
        binding = json.loads(binding_path.read_text(encoding='utf-8'))
        if binding['scope'] != scope:
            raise ValueError('existing acquisition has a different scope')
        contracts = binding['contracts']
    else:
        client = PublicClient(transport=transport, timeout=args.timeout, retries=0, max_requests=2, max_seconds=120)
        contracts = Collector(client).discover(archive=root / 'discovery')
        contracts = sorted((row for row in contracts if row['quoteAsset'] == 'USDT'
                            and row['marginAsset'] == 'USDT'), key=lambda row: row['symbol'])
        binding = dict(scope=scope, acquired_at=datetime.now(timezone.utc).isoformat(),
                       contracts=contracts, historical_universe='CURRENT_SURVIVORS_NOT_PIT')
        write_json(binding_path, binding)
    grid = pd.date_range(utc(args.start), utc(args.end), freq='h', inclusive='left')
    bar_frames, funding_frames, metadata, qualification = {}, {}, {}, []
    for number, contract in enumerate(contracts, 1):
        symbol = contract['symbol']
        destination = root / 'symbols' / symbol
        if (destination / 'latest.json').exists():
            reader = Reader(destination)
            manifest = reader.manifest
            if (manifest['range']['start_ms'] != start_ms
                    or manifest['range']['end_ms'] != end_ms
                    or manifest['interval'] != '1h'
                    or manifest['contract']['symbol'] != symbol):
                raise ValueError('existing symbol snapshot differs from acquisition scope')
        else:
            client = PublicClient(transport=transport, timeout=args.timeout, retries=0,
                                  max_requests=100, max_seconds=3600)
            reader = Collector(client).collect(symbol=symbol, start=args.start, end=args.end,
                                               interval='1h', output=destination)
            manifest = reader.manifest
        frame = reader.read('bars').data.copy().set_index('open_time').reindex(grid)
        frame = frame[['close', 'quote_volume']].apply(pd.to_numeric)
        events = reader.read('funding').data
        bar_frames[symbol] = frame
        funding_frames[symbol] = events
        metadata[symbol] = manifest['contract']
        row = dict(symbol=symbol, snapshot=str(reader.root), data_version=manifest['data_version'],
                   observed_hours=int(frame.close.notna().sum()), funding_events=len(events),
                   first_observed_hour=(frame.close.first_valid_index().isoformat()
                                        if frame.close.notna().any() else None),
                   last_observed_hour=(frame.close.last_valid_index().isoformat()
                                       if frame.close.notna().any() else None),
                   integrity=manifest['integrity'])
        qualification.append(row)
        write_json(root / 'acquisition-progress.json', dict(completed=number, total=len(contracts),
                                                          last_symbol=symbol))
        print(json.dumps(dict(completed=number, total=len(contracts), symbol=symbol,
                              hours=row['observed_hours'], funding_events=len(events))), flush=True)
    panel = ResearchPanel(bar_frames, funding_frames, metadata, qualification)
    allowed = eligibility(panel, **settings)
    allowed.to_parquet(root / 'eligibility-hourly.parquet')
    breadth = allowed.sum(axis=1).rename('eligible_assets')
    breadth.to_frame().to_parquet(root / 'breadth-hourly.parquet')
    daily = breadth.resample('D').agg(['min', 'median', 'max'])
    daily.to_csv(root / 'breadth-daily.csv', index_label='bar_open_utc')
    for row in qualification:
        active = allowed.index[allowed[row['symbol']]]
        row.update(eligible_hours=len(active),
                   first_eligible_hour=active[0].isoformat() if len(active) else None)
    write_json(root / 'coverage.json', dict(scope=scope, acquired_at=datetime.now(timezone.utc).isoformat(),
        universe_count=len(contracts), symbols=qualification, max_breadth=int(breadth.max()),
        hours_at_least_20=int(breadth.ge(20).sum()), hours_at_least_50=int(breadth.ge(50).sum()),
        qualification_semantics='AFTER_CLOSE_CURRENT_SURVIVORS_NOT_PIT; NO_OUTCOMES',
        hourly_index='BAR_OPEN_UTC; decision after one-hour bar closes'))
    print(json.dumps(dict(output=str(root), symbols=len(contracts),
                          max_breadth=int(breadth.max()))), flush=True)


if __name__ == '__main__':
    main()
