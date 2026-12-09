"""Isolated E008 comparison; run from repository root with PYTHONPATH=src."""
import ast
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import tracemalloc

from factorlab.integrations.binance_futures_trading import tradfi_cloud as current


def baseline_class():
    source = subprocess.check_output([
        'git', 'show', '0fbbd4e8:src/factorlab/integrations/binance_futures_trading/tradfi_cloud.py'
    ], text=True)
    node = next(n for n in ast.parse(source).body if isinstance(n, ast.ClassDef) and n.name == 'ObservationLedger')
    namespace = dict(vars(current))
    exec(compile(ast.Module(body=[node], type_ignores=[]), '<baseline>', 'exec'), namespace)
    return namespace['ObservationLedger']


def run(cls, growing):
    with tempfile.TemporaryDirectory(prefix='e008-') as directory:
        root = Path(directory)
        ledger = cls(root)
        statements = 0
        queries = 0
        writes = 0
        vm_steps = 0

        def trace(sql):
            nonlocal statements, queries, writes
            statements += 1
            operation = sql.lstrip().split(None, 1)[0].upper()
            queries += operation == 'SELECT'
            writes += operation in {'INSERT', 'UPDATE', 'DELETE', 'REPLACE'}

        def progress():
            nonlocal vm_steps
            vm_steps += 1000
            return 0

        ledger.db.set_trace_callback(trace)
        ledger.db.set_progress_handler(progress, 1000)
        tracemalloc.start()
        start = time.process_time()
        origin = datetime(2026, 11, 24, 5, tzinfo=timezone.utc)
        for i in range(2880):
            tasks = 1 + i // 60 if growing else 100
            snapshot = {
                'observed_at': (origin + timedelta(seconds=30 * i)).isoformat(),
                'market_error': 'TimeoutError' if i % 17 == 0 else None,
                'quotes': {}, 'execution_status': 'COMPLETED',
                'receipts': [{'task_id': str(t), 'status': 'COMPLETED', 'detail': 'x' * 256}
                             for t in range(tasks)],
            }
            ledger.record(snapshot)
        cpu = time.process_time() - start
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        reference = ledger.db.execute('''SELECT day,count(*),min(observed_at),
            sum(json_extract(payload,'$.market_error') IS NOT NULL)
            FROM samples GROUP BY day ORDER BY day''').fetchall()
        daily = json.loads(next(root.glob('daily-*.json')).read_text())
        assert (daily['day'], daily['samples'], daily['first_observed_at'], daily['market_failure_samples']) == reference[0]
        if hasattr(ledger, 'rebuild_summary'):
            assert ledger.db.execute('SELECT * FROM daily_summary ORDER BY day').fetchall() == reference
            before = ledger.db.total_changes
            ledger._update_summary()
            ledger.db.commit()
            assert ledger.db.total_changes - before == 1
        ledger.db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        size = (root / 'observations.sqlite3').stat().st_size
        ledger.close()
        return {'cpu_seconds': cpu, 'python_peak_bytes': peak,
                'sql_statements': statements, 'select_queries': queries, 'write_statements': writes,
                'sqlite_vm_steps_approx': vm_steps,
                'database_bytes': size, 'samples': 2880, 'reference': reference}


def memory_case(version):
    from factorlab.strategies.worker import _process_memory

    cls = baseline_class() if version == 'baseline' else current.ObservationLedger
    before = _process_memory()
    with tempfile.TemporaryDirectory(prefix='e008-memory-') as directory:
        root = Path(directory)
        db = sqlite3.connect(root / 'observations.sqlite3')
        db.execute('CREATE TABLE samples (observed_at TEXT PRIMARY KEY, day TEXT NOT NULL, payload TEXT NOT NULL)')
        origin = datetime(2026, 11, 24, 5, tzinfo=timezone.utc)
        receipts = [{'task_id': str(t), 'status': 'COMPLETED', 'detail': 'x' * 256} for t in range(100)]
        for i in range(2880):
            snapshot = {'observed_at': (origin + timedelta(seconds=i * 30)).isoformat(),
                        'market_error': None, 'quotes': {}, 'receipts': receipts,
                        'execution_status': 'COMPLETED'}
            db.execute('INSERT INTO samples VALUES (?,?,?)',
                       (snapshot['observed_at'], '2026-11-24', json.dumps(snapshot)))
        db.commit()
        db.close()
        seeded = _process_memory()
        ledger = cls(root)
        initialized = _process_memory()
        # Stay on the historical day to exercise the baseline's full daily scan.
        snapshot['observed_at'] = (origin + timedelta(seconds=86399)).isoformat()
        ledger.record(snapshot)
        after = _process_memory()
        report = json.loads(next(root.glob('daily-*.json')).read_text())
        assert report['samples'] == 2881
        ledger.close()
        return {'version': version, 'fixture': '2880 legacy observations, 100 fixed tasks',
                'before': before, 'seeded': seeded, 'initialized': initialized,
                'after_record': after, 'after_close': _process_memory()}


if __name__ == '__main__' and len(sys.argv) > 1 and sys.argv[1] == '--memory':
    print(json.dumps(memory_case(sys.argv[2])), flush=True)
elif __name__ == '__main__':
    baseline = baseline_class()
    for growing in (False, True):
        for name, cls in [('baseline', baseline), ('after', current.ObservationLedger)]:
            print(json.dumps({'scenario': 'growing' if growing else 'fixed', 'version': name,
                              **run(cls, growing)}), flush=True)
