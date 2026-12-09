"""Measure identical private backup fixtures without venue or production access."""
import argparse
from collections import Counter
from contextlib import closing
import ctypes
import json
import os
from pathlib import Path
import random
import sys
import tempfile
import time


def process_io():
    if sys.platform == 'linux':
        return {key.rstrip(':'): int(value) for key, value in
                (line.split() for line in Path('/proc/self/io').read_text().splitlines())}
    class Counters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in
                    ('read_ops', 'write_ops', 'other_ops', 'read_transfer', 'write_transfer', 'other_transfer')]
    counters = Counters()
    kernel = ctypes.windll.kernel32
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    if not kernel.GetProcessIoCounters(ctypes.c_void_p(kernel.GetCurrentProcess()), ctypes.byref(counters)):
        raise ctypes.WinError()
    return {name: getattr(counters, name) for name, _ in counters._fields_}


def memory():
    if sys.platform == 'linux':
        import resource
        pss = next(int(line.split()[1]) * 1024 for line in
                   Path('/proc/self/smaps_rollup').read_text().splitlines() if line.startswith('Pss:'))
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024, pss
    class Memory(ctypes.Structure):
        _fields_ = [('cb', ctypes.c_ulong), ('faults', ctypes.c_ulong)] + [
            (name, ctypes.c_size_t) for name in ('peak_rss', 'rss', 'peak_paged', 'paged',
            'peak_nonpaged', 'nonpaged', 'pagefile', 'peak_pagefile')]
    counters = Memory()
    counters.cb = ctypes.sizeof(counters)
    kernel = ctypes.windll.kernel32
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    if not ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.c_void_p(kernel.GetCurrentProcess()),
                                                  ctypes.byref(counters), counters.cb):
        raise ctypes.WinError()
    return counters.peak_rss, None


class Stream:
    def __init__(self, stream, counts):
        self.stream, self.counts = stream, counts

    def __getattr__(self, name):
        return getattr(self.stream, name)

    def __enter__(self):
        self.stream.__enter__()
        return self

    def __exit__(self, *args):
        return self.stream.__exit__(*args)

    def read(self, *args):
        value = self.stream.read(*args)
        self.counts['python_read_bytes'] += len(value)
        return value

    def readinto(self, buffer):
        size = self.stream.readinto(buffer)
        self.counts['python_read_bytes'] += size
        return size

    def write(self, value):
        size = self.stream.write(value)
        self.counts['python_write_bytes'] += size
        return size


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source-root', type=Path, required=True)
    p.add_argument('--revision', required=True)
    p.add_argument('--fixture', type=Path, required=True)
    p.add_argument('--prepare', action='store_true')
    p.add_argument('--padding-mib', type=int, default=16)
    p.add_argument('--output', type=Path, required=True)
    args = p.parse_args()
    sys.path[:0] = [str(args.source_root / 'src'), str(args.source_root)]
    from factorlab.integrations.binance_futures_trading import demo_cloud_backup as backup
    from factorlab.integrations.binance_futures_trading import demo_cloud_storage as storage
    from tests.integrations.test_demo_cloud_backup import _seed_execute_state
    from tests.trading.test_paper_control import controller, intent
    from factorlab.trading.storage import PaperStore, dumps
    if args.prepare:
        args.fixture.mkdir(mode=0o700)
        source = args.fixture / 'source'
        _seed_execute_state(source, include_secret_decoy=False)
        with closing(storage._connect(source / 'runtime.sqlite3', writable=True)) as db:
            db.execute('CREATE TABLE measurement_padding(payload BLOB)')
            rng = random.Random(6004)
            db.executemany('INSERT INTO measurement_padding VALUES (?)',
                           ((rng.randbytes(1024 * 1024),) for _ in range(args.padding_mib)))
        root = args.fixture / 'backups'
        root.mkdir(mode=0o700)
        backup.create_backup(source, root, name='backup-20261209T010000Z')
    snapshot = args.fixture / 'backups' / 'backup-20261209T010000Z'
    result = {'platform': sys.platform, 'python': sys.version, 'source_root': str(args.source_root),
              'revision': args.revision, 'fixture': str(args.fixture),
              'fixture_stored_bytes': sum(path.stat().st_size for path in snapshot.rglob('*') if path.is_file()),
              'workspace_free_bytes': storage.shutil.disk_usage(args.fixture).free, 'operations': []}
    encoded = json.loads((snapshot / storage._COMPRESSION_MANIFEST).read_bytes())
    result['fixture_content_inventory'] = encoded
    stored = {item['path'] for item in encoded['databases'].values()}
    result['expanded_bytes'] = sum(item['bytes'] for item in encoded['databases'].values()) + sum(
        (snapshot / name).stat().st_size for name in encoded['files'] if name not in stored)
    original_open, integrity, temporary = Path.open, storage._integrity, storage.tempfile.TemporaryDirectory
    counts = Counter()
    peak_pss = 0
    peak_workspace = 0

    def sample():
        nonlocal peak_pss, peak_workspace
        _, pss = memory()
        if pss is not None:
            peak_pss = max(peak_pss, pss)
        directories = [path for parent in (args.fixture, snapshot.parent) for path in parent.iterdir()
                       if path.name.startswith(('.snapshot-expand-', '.restore-drill-', '.snapshot-create-'))]
        peak_workspace = max(peak_workspace, sum(path.stat().st_size for directory in directories
                             for path in directory.rglob('*') if path.is_file()))

    def checked(path, **kwargs):
        counts['sqlite_integrity_checks'] += 1
        sample()
        return integrity(path, **kwargs)

    def expanded(*values, **kwargs):
        if kwargs.get('prefix', '').startswith('.snapshot-expand-'):
            counts['expansions'] += 1
        return temporary(*values, **kwargs)

    def opened(path, mode='r', *values, **kwargs):
        stream = original_open(path, mode, *values, **kwargs)
        return Stream(stream, counts) if 'b' in mode else stream

    storage._integrity, storage.tempfile.TemporaryDirectory, Path.open = checked, expanded, opened
    try:
        operations = [
            ('verify', lambda: backup.verify_backup(snapshot, work_parent=args.fixture)),
            ('drill', lambda: backup.drill_restore(snapshot, work_parent=args.fixture)),
            ('create', lambda: storage.backup_state(args.fixture / 'source', args.fixture / 'created', compressed=True)),
        ]
        for name, operation in operations:
            counts.clear()
            peak_pss = peak_workspace = 0
            sample()
            before = process_io()
            cpu, wall = time.process_time(), time.perf_counter()
            operation()
            elapsed, cpu = time.perf_counter() - wall, time.process_time() - cpu
            after = process_io()
            sample()
            rss, _ = memory()
            result['operations'].append(dict(operation=name, seconds=elapsed, cpu_seconds=cpu,
                peak_process_rss_bytes=rss, sampled_peak_pss_bytes=peak_pss or None,
                sampled_peak_workspace_bytes=peak_workspace, **counts,
                os_io_delta={key: after[key] - before[key] for key in before}))
    finally:
        storage._integrity, storage.tempfile.TemporaryDirectory, Path.open = integrity, temporary, original_open
        if (args.fixture / 'created').exists():
            storage.shutil.rmtree(args.fixture / 'created')
    control = controller()
    control.submit(intent('seed'))
    state = control.store.load()
    order, event = state.orders['seed'], state.confirmations['seed']
    control.store.close()
    with closing(PaperStore(':memory:')) as store:
        growth = []
        started = time.process_time()
        for index in range(1000):
            key = str(index)
            state.orders, state.confirmations = {key: order}, {key: event}
            assert store._dumps_paper_state(state) == dumps(state)
            if index in (9, 99, 999):
                growth.append(dict(cycles=index + 1, live_orders=1, live_confirmations=1,
                    order_memo=len(store._encoded_orders_json), confirmation_memo=len(store._encoded_confirmations_json),
                    encoded_fragment_bytes=sum(len(item[1]) for cache in
                        (store._encoded_orders_json, store._encoded_confirmations_json) for item in cache.values())))
        result['memo'] = dict(cpu_seconds=time.process_time() - started, growth=growth)
    args.output.write_text(json.dumps(result, indent=2) + '\n')


if __name__ == '__main__':
    main()
