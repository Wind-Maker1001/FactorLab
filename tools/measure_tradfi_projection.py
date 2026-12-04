"""Isolated import, projection and observation-storage resource workload."""
import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import resource
import sys
import tempfile
from time import perf_counter, process_time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--samples', type=int, default=2880)
    parser.add_argument('--metadata', type=Path)
    args = parser.parse_args()
    os.sched_setaffinity(0, sorted(os.sched_getaffinity(0))[:2])
    sys.path.insert(0, str(args.source.resolve()))
    started, cpu = perf_counter(), process_time()
    from factorlab.integrations.binance_futures_trading.tradfi_cloud import ObservationLedger
    imported = perf_counter()
    market = None if args.metadata is None else market_workload(args.metadata)
    now = datetime(2026, 12, 5, tzinfo=timezone.utc)
    with tempfile.TemporaryDirectory(prefix='tradfi-resource-') as directory:
        ledger = ObservationLedger(directory)
        for index in range(args.samples):
            at = now + timedelta(seconds=index * 30)
            ledger.record(dict(observed_at=at.isoformat(), market_error=None,
                quotes={f'ASSET{number}USDT': dict(symbol=f'ASSET{number}USDT',
                    bidPrice='400.01', askPrice='400.02', bidQty='100', askQty='101',
                    time=int(at.timestamp() * 1000), fresh=True) for number in range(8)},
                execution_status='OBSERVATION_ONLY'))
        ledger.db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        ledger.close()
        storage = sum(path.stat().st_size for path in Path(directory).iterdir() if path.is_file())
    print(json.dumps(dict(samples=args.samples, symbols=8,
        import_seconds=imported - started, wall_seconds=perf_counter() - started,
        cpu_seconds=process_time() - cpu, peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        storage_bytes=storage, public_requests=0, market=market)))


def market_workload(metadata_path):
    from types import SimpleNamespace
    from time import monotonic
    from threading import active_count
    from factorlab.integrations.binance_futures_trading.demo_market_collection import DemoSymbolCollections
    from factorlab.integrations.binance_futures_trading.observability import RequestCounts
    info = json.loads(metadata_path.read_text(encoding='utf-8'))
    symbols = [row['symbol'] for row in info['symbols']
               if row['contractType'] in {'TRADFI_PERPETUAL', 'TRADIFI_PERPETUAL'}
               and row['status'] == 'TRADING'][:8]
    requests = []
    class Reader:
        timeout = 1
        monotonic = staticmethod(lambda: monotonic())
        def __init__(self, telemetry):
            self.requests = telemetry
        def share_demo_clock(self, client):
            pass
        def demo_time(self, **kwargs):
            now = int(datetime.now(timezone.utc).timestamp() * 1000)
            return SimpleNamespace(lower_ms=now, upper_ms=now, observed_monotonic=monotonic())
        def request(self, method, path, params=None, *, signed=False):
            requests.append(path)
            if path.endswith('/exchangeInfo'):
                return info
            return dict(symbol=params['symbol'], bidPrice='400', askPrice='401',
                        time=int(datetime.now(timezone.utc).timestamp() * 1000))
    sources = DemoSymbolCollections(object(), RequestCounts(), Reader, poll_seconds=30)
    started, cpu = perf_counter(), process_time()
    try:
        sources.require(symbols)
        sources.require(symbols)
        for book in sources.collections.values():
            book.receive(after=0)
        projections = 0
        if hasattr(sources, 'observe'):
            sources.observe(symbols)
            for job in tuple(sources.bar_jobs.values()):
                job.result()
            sources.observe(symbols)
            for _ in range(10000):
                sources.projection()
            projections = 10000
        resident = next(line for line in Path('/proc/self/status').read_text().splitlines()
                        if line.startswith('VmRSS:'))
        return dict(symbols=len(symbols), book_readers=len(sources.collections),
            threads=active_count(), projections=projections, simulated_requests=len(requests),
            wall_seconds=perf_counter() - started, cpu_seconds=process_time() - cpu,
            resident=resident, exchange_info_bytes=metadata_path.stat().st_size)
    finally:
        sources.close()


if __name__ == '__main__':
    main()
