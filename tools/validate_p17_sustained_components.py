"""Bounded offline real-component ticks alongside original frozen P17 event replay.

Run inside an externally configured Linux cgroup. Historical event pacing does not
represent live calendar passage. Broker sources are deterministic integration
adapters; this is not a production service-stack or financial-equivalence claim.
"""
import argparse
from contextlib import ExitStack, closing
from datetime import timedelta
import json
import os
from pathlib import Path, PureWindowsPath
import socket
import subprocess
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tests/integrations')]
for name in ('OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'OMP_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[name] = '1'


def prohibit_network():
    def offline(event, values):
        if event in ('socket.connect', 'socket.sendto') and values[0].family in (socket.AF_INET, socket.AF_INET6):
            raise RuntimeError('offline validation prohibits IP traffic')
    sys.addaudithook(offline)


def resolve_path(root, value):
    path = PureWindowsPath(value)
    if path.drive and os.name != 'nt':
        return Path('/mnt') / path.drive[0].lower() / Path(*path.parts[1:])
    return root / value


def resource_snapshot():
    import psutil
    process = psutil.Process()
    processes = [process, *process.children(recursive=True)]
    result = []
    for item in processes:
        try:
            result.append(dict(pid=item.pid, rss_bytes=item.memory_info().rss,
                               cpu_seconds=sum(item.cpu_times()[:2])))
        except psutil.NoSuchProcess:
            pass  # A frozen Worker may finish between enumeration and sampling.
    return result


def cgroup_snapshot():
    membership = Path('/proc/self/cgroup').read_text().strip().splitlines()
    unified = next(line.split(':', 2)[2] for line in membership if line.startswith('0::'))
    root = Path('/sys/fs/cgroup') / unified.lstrip('/')
    return {name: (root / name).read_text().strip() for name in
            ('cpu.max', 'memory.max', 'memory.current', 'memory.peak', 'memory.events', 'cpu.stat')}


def replay_child(args):
    prohibit_network()
    sys.argv = [str(ROOT / 'tools/validate_portfolio_replay.py'),
                '--scenario', str(args.scenario), '--installed-root', str(args.output / 'installed'),
                '--output', str(args.output / 'replay.json'),
                '--state-output', str(args.output / 'portfolio-state.json'),
                '--event-interval-seconds', str(args.event_interval_seconds)]
    import runpy
    runpy.run_path(str(ROOT / 'tools/validate_portfolio_replay.py'), run_name='__main__')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scenario', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--ticks', type=int, default=6)
    parser.add_argument('--tick-seconds', type=float, default=60)
    parser.add_argument('--event-interval-seconds', type=float, default=60)
    parser.add_argument('--replay-child', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.replay_child:
        replay_child(args)
        return
    if args.ticks < 4 or not 0 < args.tick_seconds <= 60 or args.event_interval_seconds <= 0:
        parser.error('require at least four ticks, 0 < tick seconds <= 60 and positive event interval')
    args.output = args.output.resolve()
    args.output.mkdir(parents=True, exist_ok=False)
    scenario = json.loads(args.scenario.read_text(encoding='utf-8'))
    base = args.scenario.resolve().parent
    for key in ('package', 'initial_state'):
        scenario[key] = str(resolve_path(base, scenario[key]))
    scenario['events'] = [str(resolve_path(base, event)) for event in scenario['events']]
    for source in [scenario['package'], scenario['initial_state'], *scenario['events']]:
        if not Path(source).exists():
            raise FileNotFoundError(source)
    if len(scenario['events']) != 3:
        raise ValueError('expected the original three-event frozen scenario')
    normalized = args.output / 'scenario.json'
    normalized.write_text(json.dumps(scenario), encoding='utf-8')
    cgroup_before = cgroup_snapshot()
    if cgroup_before['memory.max'] != str(1024 ** 3):
        raise ValueError('run under external cgroup memory.max=1073741824')
    quota, period = cgroup_before['cpu.max'].split()
    if quota == 'max' or int(quota) != 2 * int(period):
        raise ValueError('run under external cgroup cpu.max equivalent to two CPUs')
    prohibit_network()
    import pytest
    from test_binance_demo_network import wired, NetworkFixture
    from factorlab.integrations.binance.client import Response
    from test_binance_demo_runtime import MemoryCredentialStore
    from test_alpaca_cloud_execution import Adapter, inputs, NOW
    from factorlab.integrations.binance_futures_trading.demo_runtime import DemoRuntime, bind_account
    from factorlab.integrations.binance_futures_trading.demo_cli import open_session
    from factorlab.integrations.binance_futures_trading.demo_session import observe_demo_account, demo_account_configuration
    from factorlab.integrations.binance_futures_trading.protocol import Credentials, Environment
    from factorlab.integrations.binance_futures_trading.tradfi_cloud import ObservationLedger, account_projection, health
    from factorlab.integrations.alpaca.cloud_execution import WeeklyExecution
    from factorlab.integrations.alpaca.cloud_runtime import weekly_window
    from factorlab.integrations import app_health

    store = MemoryCredentialStore()
    counts = dict(GET=0, POST=0, DELETE=0)
    service, _ = inputs()
    adapter = Adapter()
    paths = {name: args.output / name for name in ('binance', 'alpaca', 'tradfi')}
    for path in paths.values():
        path.mkdir(mode=0o700)
    records = []
    log = (args.output / 'replay.log').open('w')
    proc = None
    try:
        with ExitStack() as outer:
            patch = outer.enter_context(pytest.MonkeyPatch.context())
            # Source time must advance continuously, including calibration requests.
            fixture_request = NetworkFixture.__call__

            def advancing_source(source, request, timeout):
                if request.path == '/fapi/v1/time':
                    return Response(200, {}, json.dumps({'serverTime': time.time_ns() // 1000000}).encode())
                return fixture_request(source, request, timeout)

            patch.setattr(NetworkFixture, '__call__', advancing_source)
            # Reuse only the source wiring, never execute a test or pytest loop.
            wired.__wrapped__(patch)
            credential = Credentials('demo-key', 'demo-secret', Environment.DEMO)
            facts, _ = observe_demo_account(credential)
            bind_account(store, credential, facts, demo_account_configuration(facts))
            runtime_stack = ExitStack()
            outer.callback(lambda: runtime_stack.close())

            def reopen():
                nonlocal runtime_stack
                runtime_stack.close()
                runtime_stack = ExitStack()
                runtime = runtime_stack.enter_context(closing(DemoRuntime(paths['binance'])))
                session, _ = runtime_stack.enter_context(open_session(paths['binance'], store, runtime, counts))
                alpaca = runtime_stack.enter_context(closing(WeeklyExecution(paths['alpaca'], adapter, clock=lambda: NOW)))
                observer = runtime_stack.enter_context(closing(ObservationLedger(paths['tradfi'])))
                return runtime, session, alpaca, observer

            runtime, session, alpaca, observer = reopen()
            started = time.monotonic()
            proc = subprocess.Popen([sys.executable, '-I', str(Path(__file__).resolve()),
                '--replay-child', '--scenario', str(normalized), '--output', str(args.output),
                '--event-interval-seconds', str(args.event_interval_seconds)], stdout=log, stderr=subprocess.STDOUT)
            for tick in range(args.ticks):
                due = started + tick * args.tick_seconds
                threading.Event().wait(max(0, due - time.monotonic()))
                tick_started = time.monotonic()
                restart = tick == args.ticks // 2
                if restart:
                    runtime, session, alpaca, observer = reopen()
                observed_at = NOW + timedelta(seconds=tick * args.tick_seconds)
                stages = []

                def stage(name, operation):
                    before = time.monotonic()
                    value = operation()
                    stages.append(dict(name=name, seconds=time.monotonic() - before,
                                       resources=resource_snapshot(), cgroup=cgroup_snapshot()))
                    return value

                account = stage('binance_get_reconciliation', session.recover)
                stage('alpaca_weekly_execution_tick', lambda: alpaca.tick(
                    service, weekly_window(service.calendar, NOW), NOW, adapter.read_account_details()))
                snapshot = dict(observed_at=observed_at.isoformat(),
                    market_error='TimeoutError' if tick == 1 else None,
                    quotes={'QQQUSDT': {'time': observed_at.timestamp() * 1000, 'fresh': True}},
                    mode='READ_ONLY_SIGNAL_OBSERVER', target_status='NO_STRATEGY_CONFIGURED',
                    execution_status='AWAITING_SHARED_ACCOUNT_EXECUTION_INTERFACE',
                    account=account_projection(paths['binance'] / 'cloud-health.json', observed_at))
                stage('tradfi_durable_observation', lambda: observer.record(snapshot))
                published = stage('health_publication', lambda: dict(
                    tradfi=health(paths['tradfi'], observed_at),
                    alpaca=app_health.alpaca_health(paths['alpaca'], 'RUNNING', observed_at)))
                record = dict(tick=tick, restarted=restart, scheduled_monotonic=due,
                    start_lateness_seconds=tick_started - due,
                    wall_seconds=time.monotonic() - tick_started,
                    deadline_missed=time.monotonic() > due + args.tick_seconds,
                    binance_reconciled=account['reconciled'], request_counts=dict(counts),
                    alpaca_execution=alpaca.execution, health=published, stages=stages)
                records.append(record)
                with (args.output / 'ticks.jsonl').open('a', encoding='utf-8') as stream:
                    stream.write(json.dumps(record, default=str) + '\n')
            replay_code = proc.wait(timeout=180)
        from factorlab.trading.storage import decode
        replay = decode(json.loads((args.output / 'replay.json').read_text(encoding='utf-8')))
        report = dict(scope=__doc__, cgroup_before=cgroup_before, cgroup_after=cgroup_snapshot(),
            ticks=len(records), replay_returncode=replay_code, replay_events=len(replay),
            missed_tick_deadlines=sum(item['deadline_missed'] for item in records),
            worker_over_minute=sum(item['wall_seconds'] > 60 for item in replay),
            restart_tick=args.ticks // 2,
            coverage_gaps=['Binance GET reconciliation only; no synthetic POST campaign',
                'Alpaca fixed historical week; subsequent ticks exercise durable idempotent completion',
                'TradFi ledger/projection/health; not its daemon or shared-account execution',
                'Health reads actual receipts or reports missing; no synthetic healthy service status',
                'Explicit close/reopen recovery, not process crash or systemd restart',
                'P17 uses original per-event Worker lifecycle, not a permanent Worker'])
        (args.output / 'sustained.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
        print(json.dumps(report), flush=True)
        raise SystemExit(int(replay_code != 0 or len(replay) != 3
                             or report['missed_tick_deadlines'] != 0 or report['worker_over_minute'] != 0))
    finally:
        if proc is not None and proc.poll() is None:
            proc.kill()
            proc.wait()
        log.close()


if __name__ == '__main__':
    main()
