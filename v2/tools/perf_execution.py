"""Run with the installed execution interpreter, outside either repository."""
from argparse import ArgumentParser
from array import array
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from math import ceil
import os
from pathlib import Path
import platform
import sqlite3
import statistics
import sys
from tempfile import TemporaryDirectory
from time import perf_counter, process_time

start = perf_counter()
from fl2.execution import Book
from fl2.ledger import Account
from fl2.simulation import decision
from fl2policies import rules, decide
import_seconds = perf_counter() - start

ASSETS = ('stock', 'perp')


def memory():
    if os.name == 'nt':
        import ctypes as c
        data = (c.c_size_t * 12)()
        handle = c.c_void_p(-1)
        if not c.windll.psapi.GetProcessMemoryInfo(handle, c.byref(data), c.sizeof(data)):
            raise c.WinError()
        return {'rss': data[2], 'peak': data[1]}
    stats = Path('/proc/self/status').read_text().splitlines()
    fields = {r.split(':')[0]: int(r.split()[1]) * 1024 for r in stats if r.startswith(('VmRSS:', 'VmHWM:'))}
    return {'rss': fields['VmRSS'], 'peak': fields['VmHWM']}


def measure(fn, *args):
    start, cpu = perf_counter(), process_time()
    result = fn(*args)
    return {'seconds': perf_counter() - start, 'cpu': process_time() - cpu, **memory(), 'result': result}


def marks(begin, end):
    for i in range(begin, end):
        yield {'kind': 'mark', 'time': i * 60, 'price': str(100 + i % 10)}


def restore(root, count, repeats):
    def initialize(asset):
        with Book(root / asset, asset) as book:
            for i in range(0, count, 1000):
                book.append_many(marks(i, min(count, i + 1000)))
            return book.account.snapshot()

    def open_book(asset):
        with Book(root / asset, asset) as book:
            return book.account.snapshot(), book.account.time

    def backup(asset):
        with closing(sqlite3.connect(root / asset)) as db, closing(sqlite3.connect(root / (asset + '.bak'))) as out:
            db.backup(out, pages=128)
            return out.execute('SELECT count(*) FROM events').fetchone()[0]

    def catch_up(asset):
        with Book(root / asset, asset) as book:
            book.checkpoint()
            book.append_many(marks(count, count + 1000))
            return book.account.snapshot()

    with ThreadPoolExecutor(4) as pool:
        def pair(fn):
            return list(pool.map(fn, ASSETS))

        def overlap():
            copies = [pool.submit(backup, asset) for asset in ASSETS]
            recovered = pair(open_book)
            assert [f.result() for f in copies] == [count, count]
            return recovered

        seed = measure(pair, initialize)
        full = [measure(pair, open_book) for _ in range(repeats)]
        copies = measure(overlap)
        for sample in [*full, copies]:
            assert sample.pop('result') == [(s, (count - 1) * 60) for s in seed['result']]
        backlog = measure(pair, catch_up)
        delta = [measure(pair, open_book) for _ in range(repeats)]
        for sample in delta:
            assert sample.pop('result') == [(s, (count + 999) * 60) for s in backlog['result']]
        return {'per_account': count, 'seed': seed, 'full': full, 'backup_overlap': copies,
                'backlog_1000': backlog, 'incremental': delta}


def load(symbols, instances, lookback, minutes):
    package = rules('garch11')
    forecasts = {asset: dict(asset=asset, unit='pct^2', horizon='1-session', variance=1., observed_at=0, published_at=0,
                             expires_at=minutes * 60, model='garch11') for asset in ASSETS}
    # Independent planning views, not independent accounts or exchange writers.
    views = [(array('d', [100.]) * lookback, [Account(asset) for _ in range(instances)])
             for asset in ASSETS for _ in range(symbols)]
    durations, samples = [], []
    orders = 0
    for i in range(minutes + 1):
        start = perf_counter()
        tick = {'time': i * 60, 'tradable': True}
        for window, group in views:
            window[i % lookback] = 100. + i % 10
            for account in group:
                account.mark(window[i % lookback], tick['time'])
                targets, account.state, order = decision(account, tick, forecasts[account.asset], package, decide)
                if i == minutes:
                    assert not targets and not order
                else:
                    orders += order is not None
        if i < minutes:
            durations.append(perf_counter() - start)
        if i % max(1, minutes // 10) == 0:
            samples.append(memory())
    return {'symbols_per_market': symbols, 'instances_per_symbol': instances, 'window': lookback,
            'minutes': minutes, 'orders_planned': orders, 'seconds': durations, 'samples': samples,
            'median': statistics.median(durations), 'p99': sorted(durations)[ceil(.99 * minutes) - 1]}


if __name__ == '__main__':
    parser = ArgumentParser()
    parser.add_argument('--minutes', type=int, default=120)
    parser.add_argument('--repeats', type=int, default=3)
    parser.add_argument('--histories', nargs='*', type=int, default=[2000, 100000, 500000])
    parser.add_argument('--scales', nargs='*', default=['1:1:20', '16:2:750', '128:4:2000'])
    args = parser.parse_args()
    print(json.dumps({'system': platform.platform(), 'python': sys.version, 'import_s': import_seconds,
                      'modules': sorted({x.partition('.')[0] for x in sys.modules}), **memory()}), flush=True)
    for count in args.histories:
        with TemporaryDirectory() as root:
            print(json.dumps(restore(Path(root), count, args.repeats)), flush=True)
    for scale in args.scales:
        print(json.dumps(measure(load, *map(int, scale.split(':')), args.minutes)), flush=True)
