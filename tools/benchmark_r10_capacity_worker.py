"""Isolated AUDIT-R10 capacity-reader and guarded-import comparisons."""
import argparse
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))


def child(args):
    from factorlab.strategies import worker
    if args.kind == 'worker':
        package = Path(args.fixture)
        manifest = {'calendar_timezone': 'America/New_York'}
        if args.mode == 'before':
            source = subprocess.check_output(['git', 'show', args.base + ':src/factorlab/strategies/worker.py'], cwd=ROOT)
            exec(compile(source, worker.__file__, 'exec'), worker.__dict__)
        started, cpu = time.perf_counter(), time.process_time()
        worker._prepare_runtime(ROOT / 'src', package, manifest)
        from zoneinfo import ZoneInfo
        from datetime import datetime
        assert datetime(2026, 6, 1, tzinfo=ZoneInfo('America/New_York')).tzname() == 'EDT'
        print(json.dumps(dict(mode=args.mode, kind=args.kind, seconds=time.perf_counter() - started,
                              cpu_seconds=time.process_time() - cpu, memory=worker._process_memory(),
                              numeric_imported='numpy' in sys.modules)))
        return
    from factorlab.integrations.runtime_capacity import latest_capacity_sample
    from factorlab.integrations.binance_futures_trading.demo_cloud_monitor import load_jsonl
    path = Path(args.fixture)
    original = Path.open
    read_bytes = 0
    class Counting:
        def __init__(self, stream):
            self.stream = stream
        def __enter__(self):
            return self
        def __exit__(self, *unused):
            self.stream.close()
        def __iter__(self):
            for line in self.stream:
                nonlocal read_bytes
                read_bytes += len(line.encode('utf-8')) if isinstance(line, str) else len(line)
                yield line
        def seek(self, *values):
            return self.stream.seek(*values)
        def read(self, size):
            nonlocal read_bytes
            value = self.stream.read(size)
            read_bytes += len(value)
            return value
    def opened(target, *values, **kwargs):
        stream = original(target, *values, **kwargs)
        return Counting(stream) if target == path else stream
    started, cpu = time.perf_counter(), time.process_time()
    with patch.object(Path, 'open', opened):
        for _ in range(100):
            if args.mode == 'before':
                rows = load_jsonl(path)
                value = rows[-1]
                del rows
            else:
                value = latest_capacity_sample(path)
            assert value['observed_at'] == 1999
    print(json.dumps(dict(mode=args.mode, kind=args.kind, repetitions=100,
                          seconds=time.perf_counter() - started, cpu_seconds=time.process_time() - cpu,
                          file_bytes=path.stat().st_size, read_bytes=read_bytes, memory=worker._process_memory())))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--child', action='store_true')
    parser.add_argument('--kind', choices=['worker', 'capacity'])
    parser.add_argument('--mode', choices=['before', 'after'])
    parser.add_argument('--fixture')
    parser.add_argument('--base', default='0fbbd4e8')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    if args.child:
        child(args)
        return
    results = []
    with tempfile.TemporaryDirectory(prefix='factorlab-r10-') as folder:
        package = Path(folder) / 'strategy'
        package.mkdir()
        (package / 'plain.py').write_text('from zoneinfo import ZoneInfo\n')
        fixture = Path(folder) / 'capacity.jsonl'
        with fixture.open('w', encoding='utf-8', newline='\n') as stream:
            for index in range(2000):
                stream.write(json.dumps(dict(observed_at=index, padding='x' * 4100)) + '\n')
        for kind, target in [('capacity', fixture), ('worker', package)]:
            for mode in ['before', 'after']:
                for _ in range(3):
                    raw = subprocess.check_output([sys.executable, '-I', str(Path(__file__).resolve()),
                        '--child', '--kind', kind, '--mode', mode, '--fixture', str(target), '--base', args.base], cwd=ROOT)
                    results.append(json.loads(raw))
    result = dict(python=sys.version, platform=sys.platform, baseline=args.base, results=results)
    encoded = json.dumps(result, indent=2) + '\n'
    if args.output:
        args.output.write_text(encoded, encoding='utf-8')
    print(encoded)


if __name__ == '__main__':
    main()
