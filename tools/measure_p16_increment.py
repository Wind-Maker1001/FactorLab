"""Bounded incremental public acquisition from captured per-symbol watermarks."""
import argparse
from dataclasses import asdict
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from time import monotonic, process_time

from measure_p16_demo_market import CaptureReader
from factorlab.integrations.binance_futures_trading.demo_market_feed import read_closed_bars
from factorlab.trading.storage import dumps


def advance(db, reader, server, *, max_hours=24):
    boundary = server // 3600000 * 3600000
    watermarks = db.execute('SELECT symbol,max(closed_at) FROM bars GROUP BY symbol ORDER BY symbol').fetchall()
    if len(watermarks) != 30:
        raise ValueError('30 persisted symbol watermarks required')
    plans = [(symbol, int(datetime.fromisoformat(closed).timestamp()) * 1000)
             for symbol, closed in watermarks]
    if any(start > boundary or boundary-start > max_hours*3600000 for _, start in plans):
        raise ValueError('incremental window outside declared bound')
    result = dict(boundary_ms=boundary, new_bars=0, symbols_advanced=0, watermarks={})
    for symbol, start in plans:
        bars, _, _ = read_closed_bars(reader, symbol=symbol, interval='1h', start=start,
            page_boundary=boundary, server=server, receipt_clock=lambda: datetime.now(timezone.utc))
        if any(bar.quote_volume is None for bar in bars):
            raise ValueError('exchange quote volume required')
        with db:
            db.executemany('INSERT INTO bars VALUES(?,?,?)',
                ((symbol, bar.closed_at.isoformat(), dumps(asdict(bar))) for bar in bars))
            # Keep the same bounded shared history after advancing.
            db.execute('DELETE FROM bars WHERE symbol=? AND closed_at NOT IN '
                       '(SELECT closed_at FROM bars WHERE symbol=? ORDER BY closed_at DESC LIMIT 1440)',
                       (symbol, symbol))
        result['new_bars'] += len(bars)
        result['symbols_advanced'] += bool(bars)
        result['watermarks'][symbol] = dict(start_ms=start, end_ms=boundary)
    return result


def measure(database, output):
    import resource
    output.mkdir(parents=True, exist_ok=False)
    source = sqlite3.connect(f'file:{database.resolve().as_posix()}?mode=ro', uri=True)
    db = sqlite3.connect(output / 'market.sqlite3')
    source.backup(db)
    source.close()
    # Preserve the original capture separately; response counts here describe this increment only.
    db.execute('DELETE FROM responses')
    db.commit()
    reader = CaptureReader(db, max_requests=32, max_seconds=120)
    started, cpu = monotonic(), process_time()
    summary = dict(scope='official incremental public bars from persisted watermarks',
                   concurrency=1, cache='warm; copied cold-acquisition database', max_hours=24)
    try:
        server = reader.request('GET', '/fapi/v1/time')['serverTime']
        info = reader.request('GET', '/fapi/v1/exchangeInfo')
        eligible = {row['symbol'] for row in info['symbols']
                    if row['status'] == 'TRADING' and row['quoteAsset'] == 'USDT'}
        symbols = {row[0] for row in db.execute('SELECT DISTINCT symbol FROM bars')}
        unavailable = sorted(symbols - eligible)
        if unavailable:
            raise ValueError(f'persisted symbols no longer eligible: {unavailable}')
        summary.update(advance(db, reader, server))
        summary.update(status='complete', retained_bars=db.execute('SELECT count(*) FROM bars').fetchone()[0])
    except Exception as error:
        summary.update(status='failed', error_type=type(error).__name__, error=str(error))
        raise
    finally:
        summary.update(elapsed_seconds=monotonic()-started, cpu_seconds=process_time()-cpu,
                       peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                       requests=dict(reader.counts))
        db.close()
        (output/'measurement.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
    print(json.dumps(summary, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    measure(args.database, args.output)
