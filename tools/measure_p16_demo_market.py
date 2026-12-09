"""Bounded, credential-free official Demo market acquisition measurement (Linux)."""
import argparse
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from time import monotonic, process_time
import urllib.parse
import urllib.request

from factorlab.integrations.binance_futures_trading.protocol import Environment
from factorlab.integrations.binance_futures_trading.market_admission import PublicHistoryAdmission, HISTORY_PATHS
from factorlab.integrations.binance.market import symbol_name
from factorlab.integrations.binance_futures_trading.demo_market_feed import read_closed_bars
from factorlab.trading.storage import dumps


SYMBOLS = ('BTCUSDT ETHUSDT BNBUSDT SOLUSDT XRPUSDT DOGEUSDT ADAUSDT AVAXUSDT '
           'LINKUSDT DOTUSDT LTCUSDT BCHUSDT TRXUSDT ETCUSDT NEARUSDT ATOMUSDT '
           'UNIUSDT AAVEUSDT FILUSDT ARBUSDT OPUSDT INJUSDT SUIUSDT APTUSDT '
           'TONUSDT XLMUSDT HBARUSDT VETUSDT RENDERUSDT WIFUSDT').split()


class CaptureReader:
    def __init__(self, db, *, max_requests=160, max_seconds=600):
        self.db = db
        self.counts = Counter()
        self.started = monotonic()
        self.max_requests, self.max_seconds = max_requests, max_seconds
        self.admission = PublicHistoryAdmission()

    def request(self, method, path, params=None, *, signed=False):
        if method != 'GET' or signed or path not in {
                '/fapi/v1/time', '/fapi/v1/exchangeInfo', '/fapi/v1/klines',
                '/fapi/v1/premiumIndex', '/fapi/v1/fundingRate'}:
            raise ValueError('unsigned public market GET required')
        if sum(self.counts.values()) >= self.max_requests:
            raise RuntimeError('request budget exhausted')
        if monotonic() - self.started >= self.max_seconds:
            raise RuntimeError('acquisition deadline reached')
        if path in HISTORY_PATHS:
            delay = self.admission.reserve(path, params or {})
            if delay:
                raise RuntimeError(f'exchange quota unavailable; retry after {delay:.3f} seconds')
        self.counts[path] += 1
        started = monotonic()
        query = urllib.parse.urlencode(params or {})
        url = Environment.DEMO.host + path + ('?' + query if query else '')
        with urllib.request.urlopen(url, timeout=15) as response:
            headers = dict(response.headers.items())
            payload = json.load(response)
        if path == '/fapi/v1/exchangeInfo':
            self.admission.configure(payload)
        self.admission.observe(path, headers,
            exchange_now=payload['serverTime'] / 1000 if path == '/fapi/v1/time' else None)
        self.db.execute('INSERT INTO responses VALUES(?,?,?,?,?,?)',
            (path, json.dumps(params or {}), datetime.now(timezone.utc).isoformat(),
             monotonic() - started, json.dumps(payload), json.dumps(headers)))
        self.db.commit()
        return payload


def measure(output, symbols):
    import resource
    symbols = [symbol_name(symbol) for symbol in symbols]
    if len(symbols) != 30 or len(set(symbols)) != 30:
        raise ValueError('exactly 30 distinct symbols required')
    output.mkdir(parents=True, exist_ok=False)
    db = sqlite3.connect(output / 'market.sqlite3')
    db.execute('CREATE TABLE responses(endpoint TEXT,parameters TEXT,received_at TEXT,'
               'seconds REAL,payload TEXT,headers TEXT)')
    db.execute('CREATE TABLE bars(symbol TEXT,closed_at TEXT,payload TEXT,'
               'PRIMARY KEY(symbol,closed_at))')
    reader = CaptureReader(db)
    started, cpu = monotonic(), process_time()
    summary = dict(source=BASE, symbols=symbols, hours=1440, concurrency=1,
                   cache='cold', scope='public acquisition and persisted ClosedBar; no Worker or account execution')
    try:
        server = reader.request('GET', '/fapi/v1/time')['serverTime']
        info = reader.request('GET', '/fapi/v1/exchangeInfo')
        contracts = {row['symbol']: row for row in info['symbols']}
        for symbol in symbols:
            contract = contracts[symbol]
            if contract['status'] != 'TRADING' or contract['quoteAsset'] != 'USDT':
                raise ValueError(f'{symbol}: trading USDT contract required')
        summary['rate_limits'] = info['rateLimits']
        boundary = server // 3600000 * 3600000
        start = boundary - 1440 * 3600000
        summary.update(start_ms=start, boundary_ms=boundary)
        for symbol in symbols:
            cursor = start
            while cursor < boundary:
                end = min(boundary, cursor + 499 * 3600000)
                bars, _, _ = read_closed_bars(reader, symbol=symbol, interval='1h',
                    start=cursor, page_boundary=end, server=server,
                    receipt_clock=lambda: datetime.now(timezone.utc))
                if any(bar.quote_volume is None for bar in bars):
                    raise ValueError('official quote volume required')
                db.executemany('INSERT INTO bars VALUES(?,?,?)',
                    ((symbol, bar.closed_at.isoformat(), dumps(asdict(bar))) for bar in bars))
                db.commit()
                cursor = end
            reader.request('GET', '/fapi/v1/premiumIndex', {'symbol': symbol})
            reader.request('GET', '/fapi/v1/fundingRate',
                           {'symbol': symbol, 'startTime': start, 'endTime': boundary - 1, 'limit': 1000})
        summary.update(status='complete', bars=db.execute('SELECT count(*) FROM bars').fetchone()[0])
    except Exception as error:
        summary.update(status='failed', error_type=type(error).__name__, error=str(error))
        raise
    finally:
        summary.update(elapsed_seconds=monotonic() - started,
                       cpu_seconds=process_time() - cpu,
                       peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                       requests=dict(reader.counts))
        db.close()
        summary['database_bytes'] = (output / 'market.sqlite3').stat().st_size
        (output / 'measurement.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--symbols', nargs=30, default=SYMBOLS)
    args = parser.parse_args()
    print(json.dumps(measure(args.output, args.symbols), indent=2))
