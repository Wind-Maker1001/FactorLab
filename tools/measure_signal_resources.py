"""Measure serial installed V2 decisions using prebuilt events; no market readers.

Run inside an externally constrained process-tree cgroup or Windows Job Object.
The plan is an array of {version, package, event} paths relative to the plan.
"""
import argparse
import gc
import json
import os
from pathlib import Path
import sqlite3
import sys
import time

for name in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[name] = '1'

import psutil
from factorlab.strategies.loader import LoadedStrategy
from factorlab.strategies.package import install_package
from factorlab.trading.storage import decode, dumps


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plan', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--workspace', type=Path, required=True)
    parser.add_argument('--rounds', type=int, default=3)
    args = parser.parse_args()
    args.workspace.mkdir(parents=True, exist_ok=True)
    plan = json.loads(args.plan.read_text(encoding='utf-8'))
    process = psutil.Process()
    cgroup = None
    if sys.platform == 'linux':
        relative = Path('/proc/self/cgroup').read_text().strip().split('::')[1]
        cgroup = Path('/sys/fs/cgroup') / relative.lstrip('/')

    def snapshot():
        result = dict(host_rss_bytes=process.memory_info().rss,
                      child_pids=[child.pid for child in process.children(recursive=True)],
                      host_cpu_seconds=sum(process.cpu_times()[:2]))
        if cgroup is not None:
            for name in ('memory.current', 'memory.peak', 'memory.swap.current', 'memory.events', 'cpu.stat'):
                result[name] = (cgroup / name).read_text().strip()
        return result

    report = dict(platform=sys.platform, idle=snapshot(), rounds=args.rounds, decisions=[])
    def save():
        args.output.write_text(json.dumps(report, indent=2), encoding='utf-8')
    save()
    db_path = args.workspace / 'checkpoints.sqlite'
    with sqlite3.connect(db_path) as db:
        db.execute('CREATE TABLE IF NOT EXISTS checkpoints (version TEXT PRIMARY KEY, state TEXT NOT NULL)')
    for round_index in range(args.rounds):
        for release in plan:
            installed, _ = install_package(args.plan.parent / release['package'], args.workspace / 'installed')
            event = decode(json.loads((args.plan.parent / release['event']).read_text(encoding='utf-8')))
            before = snapshot()
            started = time.perf_counter()
            loaded = LoadedStrategy.from_strategy_package(installed, trusted=True, timeout=120)
            record = dict(version=release['version'], round=round_index, before=before,
                          describe_receipt=loaded.last_worker_receipt)
            try:
                # Repeat identical decisions, not a historical account simulation.
                decision = loaded.decide(event, {})
                record['decide_receipt'] = loaded.last_worker_receipt
                record['decision_wall_seconds'] = time.perf_counter() - started
                persist = time.perf_counter()
                encoded = dumps(decision.state)
                with sqlite3.connect(db_path) as db:
                    db.execute('INSERT INTO checkpoints VALUES (?,?) ON CONFLICT(version) DO UPDATE SET state=excluded.state',
                               (release['version'], encoded))
                record['sqlite_save_seconds'] = time.perf_counter() - persist
                recover = time.perf_counter()
                with sqlite3.connect(db_path) as db:
                    restored = decode(json.loads(db.execute('SELECT state FROM checkpoints WHERE version=?',
                                                           (release['version'],)).fetchone()[0]))
                assert restored == decision.state
                record['sqlite_recover_seconds'] = time.perf_counter() - recover
                record['checkpoint_bytes'] = len(encoded.encode('utf-8'))
                resumed = loaded.decide(event, restored)
                assert resumed.targets == {}
                record['resume_receipt'] = loaded.last_worker_receipt
                record['targets'] = {s: str(q) for s, q in decision.targets.items()}
            except Exception as error:
                record['failure'] = dict(type=type(error).__name__, message=str(error))
                record['failed_receipt'] = loaded.last_worker_receipt
                report['decisions'].append(record)
                report['after_failure'] = snapshot()
                save()
                raise
            finally:
                loaded.close()
            del loaded, event, decision, resumed, restored, encoded
            gc.collect()
            record['after_reap_and_gc'] = snapshot()
            record['total_wall_seconds'] = time.perf_counter() - started
            report['decisions'].append(record)
            save()
    report['final'] = snapshot()
    report['sqlite_bytes'] = db_path.stat().st_size
    save()
    print(json.dumps(dict(output=str(args.output), decisions=len(report['decisions']), final=report['final'])), flush=True)


if __name__ == '__main__':
    main()
