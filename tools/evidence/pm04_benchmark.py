"""Isolated localhost WebSocket/SQLite/monitor measurements; never contact a venue."""
import argparse
import asyncio
from contextlib import closing
import cProfile
import io
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import platform
import pstats
import resource
import sqlite3
import subprocess
import sys
import tempfile
from time import perf_counter, perf_counter_ns, process_time

from websockets.asyncio.client import connect
from websockets.asyncio.server import serve

from factorlab.prediction.stress.monitor import LatencyHistogram, Monitor, synthetic_relations
from tools.evidence.runtime_capacity import snapshot


def capacity():
    return snapshot(pids=[os.getpid()])


def message(i, contracts):
    return dict(sequence=i, contract=i % contracts, side='ask', price=4500,
                quantity=100 if (i // contracts) % 2 == 0 else 0,
                sent_ns=perf_counter_ns())


async def measure(args):
    start, cpu = perf_counter(), process_time()
    before = capacity()
    matrix = json.loads(Path(args.matrix).read_text())
    monitor = Monitor(args.contracts, synthetic_relations(args.contracts, args.degree, matrix),
                      incremental=args.mode == 'incremental')
    initialized = capacity()
    stages = {name: LatencyHistogram() for name in
              ('receive_to_compute', 'parse', 'book_index', 'math', 'queue', 'pipeline', 'sqlite', 'log')}
    queue = asyncio.Queue(maxsize=args.queue)
    queue_peak = 0
    samples = []
    monitor_cpu = 0.
    received = processed = 0
    send_wait = LatencyHistogram()
    with tempfile.TemporaryDirectory(prefix='factorlab-pm04-bench-') as temporary:
        root = Path(temporary)
        with closing(sqlite3.connect(root / 'events.sqlite3')) as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('PRAGMA synchronous=FULL')
            db.execute('CREATE TABLE events(sequence INTEGER PRIMARY KEY, payload TEXT NOT NULL)')
            logger = logging.getLogger('pm04.' + str(os.getpid()))
            logger.setLevel(logging.INFO)
            handler = RotatingFileHandler(root / 'monitor.log', maxBytes=1024 * 1024, backupCount=1)
            logger.addHandler(handler)
            pending = []
            last_sample = perf_counter()

            async def producer(socket):
                nonlocal monitor_cpu
                begin = perf_counter()
                for i in range(args.messages):
                    if args.rate and i % 32 == 0:
                        remaining = i / args.rate - (perf_counter() - begin)
                        if remaining > 0:
                            await asyncio.sleep(remaining)
                    t = perf_counter_ns()
                    await socket.send(json.dumps(message(i, args.contracts), separators=(',', ':')))
                    send_wait.add(perf_counter_ns() - t)
                    if i % 64 == 0:
                        await asyncio.sleep(0)
                await socket.close()

            async def receiver(uri):
                nonlocal received, queue_peak
                async with connect(uri, compression=None, max_queue=16, max_size=4096) as socket:
                    async for raw in socket:
                        receipt = perf_counter_ns()
                        await queue.put((receipt, raw))
                        queue_peak = max(queue_peak, queue.qsize())
                        received += 1
                await queue.put(None)

            async def consumer():
                nonlocal processed, last_sample, monitor_cpu
                while True:
                    item = await queue.get()
                    if item is None:
                        break
                    receipt, raw = item
                    t = perf_counter_ns()
                    stages['queue'].add(t - receipt)
                    data = json.loads(raw)
                    parsed = perf_counter_ns()
                    affected = monitor.update(data)
                    indexed = perf_counter_ns()
                    monitor.compute(affected)
                    computed = perf_counter_ns()
                    stages['parse'].add(parsed - t)
                    stages['book_index'].add(indexed - parsed)
                    stages['math'].add(computed - indexed)
                    stages['receive_to_compute'].add(computed - receipt)
                    stages['pipeline'].add(computed - data['sent_ns'])
                    if args.sqlite_batch:
                        pending.append((data['sequence'], raw))
                        if len(pending) >= args.sqlite_batch:
                            written = perf_counter_ns()
                            with db:
                                db.executemany('INSERT INTO events VALUES (?,?)', pending)
                                if args.retention_rows:
                                    db.execute('DELETE FROM events WHERE sequence < ?',
                                               (data['sequence'] - args.retention_rows + 1,))
                            stages['sqlite'].add(perf_counter_ns() - written)
                            pending.clear()
                    if args.logging:
                        written = perf_counter_ns()
                        logger.info('%s', json.dumps(dict(sequence=data['sequence'], relations=len(affected))))
                        stages['log'].add(perf_counter_ns() - written)
                    processed += 1
                    if args.sample_seconds and perf_counter() - last_sample >= args.sample_seconds:
                        observed = process_time()
                        sample = capacity()
                        monitor_cpu += process_time() - observed
                        samples.append(dict(elapsed_seconds=perf_counter() - start,
                                            messages=processed, capacity=sample))
                        last_sample = perf_counter()
                    if processed % 64 == 0:
                        await asyncio.sleep(0)

            worker_result = None

            async def worker():
                nonlocal worker_result
                path = root / 'worker.json'
                child = await asyncio.create_subprocess_exec(
                    sys.executable, '-m', 'tools.evidence.pm04_worker', '--output', str(path),
                    '--calls', str(args.worker_calls), '--concurrency', '4',
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
                stdout, stderr = await child.communicate()
                if child.returncode:
                    raise RuntimeError((stdout + stderr).decode())
                worker_result = json.loads(path.read_text())

            measurement_start, measurement_cpu = perf_counter(), process_time()
            async with serve(producer, '127.0.0.1', 0, compression=None, max_queue=16) as server:
                port = server.sockets[0].getsockname()[1]
                jobs = [receiver(f'ws://127.0.0.1:{port}'), consumer()]
                if args.worker_calls:
                    jobs.append(worker())
                await asyncio.gather(*jobs)
            if pending:
                written = perf_counter_ns()
                with db:
                    db.executemany('INSERT INTO events VALUES (?,?)', pending)
                    if args.retention_rows:
                        db.execute('DELETE FROM events WHERE sequence < ?',
                                   (args.messages - args.retention_rows,))
                stages['sqlite'].add(perf_counter_ns() - written)
            elapsed = perf_counter() - measurement_start
            pipeline_cpu = process_time() - measurement_cpu
            handler.close()
            logger.removeHandler(handler)
            final = capacity()
            stored_rows = db.execute('SELECT count(*) FROM events').fetchone()[0]
            page_count = db.execute('PRAGMA page_count').fetchone()[0]
            storage = dict(rows=stored_rows, database_bytes=(root / 'events.sqlite3').stat().st_size,
                           wal_bytes=Path(str(root / 'events.sqlite3') + '-wal').stat().st_size,
                           page_count=page_count,
                           log_bytes=sum(p.stat().st_size for p in root.glob('monitor.log*')))
    if processed != args.messages or received != args.messages:
        raise RuntimeError('benchmark lost messages')
    return dict(schema_version=1, evidence='ISOLATED_LOCALHOST_SYNTHETIC_NOT_VENUE_E2E',
                environment=dict(platform=platform.platform(), machine=platform.machine(),
                                 python=platform.python_version(), sqlite=sqlite3.sqlite_version),
                config=vars(args), received=received, processed=processed,
                measurement_seconds=elapsed, messages_per_second=processed / elapsed,
                total_seconds=perf_counter() - start, parent_cpu_seconds=process_time() - cpu,
                pipeline_cpu_seconds=pipeline_cpu, sampler_cpu_seconds=monitor_cpu,
                recomputed_relations=monitor.recomputed, relation_count=len(monitor.relations),
                queue_peak=queue_peak, queue_policy='lossless bounded FIFO; backpressure, no dropping',
                stages={k: v.report() for k, v in stages.items()}, send_wait=send_wait.report(),
                before=before, initialized=initialized, final=final, samples=samples, storage=storage,
                worker=worker_result,
                rss_peak_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                cache=dict(book_levels=sum(len(b['ask']) + len(b['bid']) for b in monitor.books),
                           cached_edges=len(monitor.edges), retained_messages=0))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True)
    parser.add_argument('--matrix', default='configs/research/pm04_matrix.json')
    parser.add_argument('--contracts', type=int, default=1000)
    parser.add_argument('--degree', type=int, default=1)
    parser.add_argument('--messages', type=int, default=20000)
    parser.add_argument('--rate', type=float, default=0)
    parser.add_argument('--mode', choices=('incremental', 'full'), default='incremental')
    parser.add_argument('--queue', type=int, default=256)
    parser.add_argument('--sqlite-batch', type=int, default=0)
    parser.add_argument('--retention-rows', type=int, default=10000)
    parser.add_argument('--logging', action='store_true')
    parser.add_argument('--sample-seconds', type=float, default=0)
    parser.add_argument('--profile', action='store_true')
    parser.add_argument('--worker-calls', type=int, default=0)
    args = parser.parse_args()
    if (args.contracts < 2 or not 1 <= args.degree < args.contracts or args.messages < 1
            or args.queue < 1 or args.rate < 0 or args.sqlite_batch < 0 or args.retention_rows < 0):
        parser.error('invalid benchmark size/rate/queue/storage parameters')
    profiler = cProfile.Profile() if args.profile else None
    if profiler:
        profiler.enable()
    result = asyncio.run(measure(args))
    if profiler:
        profiler.disable()
        text = io.StringIO()
        pstats.Stats(profiler, stream=text).sort_stats('cumulative').print_stats(30)
        result['profile_cumulative_top30'] = text.getvalue()
    path = Path(args.output)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x') as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
    print(json.dumps(dict(output=str(path), throughput=result['messages_per_second'],
                          compute_p99_ms=result['stages']['receive_to_compute']['p99_ms'],
                          peak_rss_kib=result['rss_peak_kib'])))


if __name__ == '__main__':
    main()
