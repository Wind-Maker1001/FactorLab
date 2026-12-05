"""Replay prepared causal V2 events without loading research data readers in the host."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sys
import time

import psutil

for name in ('OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'OMP_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[name] = '1'

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from factorlab.strategies.loader import LoadedStrategy
from factorlab.strategies.package import install_package
from factorlab.trading.storage import decode, dumps


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scenario', type=Path, required=True,
                        help='JSON containing package, initial_state, and ordered event file paths')
    parser.add_argument('--installed-root', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--state-output', type=Path, required=True)
    parser.add_argument('--repetitions', type=int, default=1,
                        help='Repeat the same causal window from its initial checkpoint in one host')
    parser.add_argument('--event-interval-seconds', type=float, default=0,
                        help='Monotonic historical event replay pacing, not live calendar time')
    args = parser.parse_args()
    if args.event_interval_seconds < 0:
        parser.error('event interval must be nonnegative')
    replay_started = time.monotonic()
    scenario = json.loads(args.scenario.read_text(encoding='utf-8'))
    root = args.scenario.resolve().parent
    installed, manifest = install_package(root / scenario['package'], args.installed_root)
    process = psutil.Process()

    def host_snapshot():
        memory = process.memory_full_info()._asdict()
        return dict(memory_bytes=memory, cpu_seconds=sum(process.cpu_times()[:2]),
                    child_pids=[child.pid for child in process.children(recursive=True)])

    reports = []
    for repetition, path in ((r, p) for r in range(args.repetitions) for p in scenario['events']):
        if path == scenario['events'][0]:
            state = decode(json.loads((root / scenario['initial_state']).read_text(encoding='utf-8'))) if scenario.get('initial_state') else {}
        event = decode(json.loads((root / path).read_text(encoding='utf-8')))
        scheduled = replay_started + len(reports) * args.event_interval_seconds
        # Event pacing is deliberately independent of the historical event timestamps.
        import threading
        threading.Event().wait(max(0, scheduled - time.monotonic()))
        lateness = max(0, time.monotonic() - scheduled)
        before = host_snapshot()
        started = time.perf_counter()
        with closing(LoadedStrategy.from_strategy_package(installed, trusted=True, timeout=60)) as loaded:
            try:
                decision = loaded.decide(event, state)
            except Exception as error:
                reports.append(dict(event_id=event['event_id'], failure=f'{type(error).__name__}: {error}',
                                    worker_receipt=loaded.last_worker_receipt))
                args.output.write_text(dumps(reports), encoding='utf-8')
                raise
            receipt = loaded.last_worker_receipt
        state = decode(json.loads(dumps(decision.state)))
        portfolio = state['checkpoint']['portfolio']
        reports.append(dict(repetition=repetition, event_id=event['event_id'], package_id=manifest['package_id'],
                            wall_seconds=time.perf_counter() - started, worker_receipt=receipt,
                            schedule_lateness_seconds=lateness,
                            pacing='historical event replay, not live calendar',
                            host_before=before, host_after_worker_reap=host_snapshot(),
                            completed_returns=len(portfolio['budget']['history']),
                            budget_information_date=portfolio['budget']['information_date'],
                            checkpoint_bytes=len(dumps(state).encode()),
                            targets=dict(decision.targets), order_sequence=list(decision.order_sequence)))
        args.state_output.write_text(dumps(state), encoding='utf-8')
        args.output.write_text(dumps(reports), encoding='utf-8')
        print(dumps(reports[-1]), flush=True)


if __name__ == '__main__':
    main()
