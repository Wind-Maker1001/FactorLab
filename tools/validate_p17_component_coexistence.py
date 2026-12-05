"""Bounded offline component-fixture coexistence; not a service-stack capacity test."""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

COMPONENTS = {
    'binance_execute': ['tests/integrations/test_binance_demo_runtime.py::test_demo_smoke_lifecycle_and_reopen'],
    'alpaca_execute': ['tests/integrations/test_alpaca_cloud_execution.py'],
    'tradfi_observer': ['tests/integrations/test_tradfi_cloud.py'],
    'health': ['tests/integrations/test_app_health_publication.py',
               'tests/integrations/test_demo_v2_execute_health.py'],
    'portfolio_runtime': ['tools/validation/test_p17_frozen_coexistence.py'],
}


def child(args):
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root / 'src'), str(root / 'tests/integrations')]
    os.chdir(root)
    control = socket.socket(fileno=args.control_fd)
    blocked = []

    def offline(event, values):
        if event == 'socket.connect' and values[0].family in (socket.AF_INET, socket.AF_INET6):
            blocked.append(str(values[1]))
            raise RuntimeError('offline validation prohibits IP connections')

    sys.addaudithook(offline)
    import pytest

    class Barrier:
        def pytest_collection_finish(self, session):
            control.sendall(b'R')
            assert control.recv(1) == b'G'
            self.started = time.monotonic_ns()

    barrier = Barrier()
    started = time.monotonic_ns()
    with tempfile.TemporaryDirectory(prefix='p17-coexist-' + args.component) as temp:
        result = pytest.main(['-q', '-p', 'no:cacheprovider', '--basetemp',
                              str(Path(temp) / 'tests'),
                              *COMPONENTS[args.component]], plugins=[barrier])
    ended = time.monotonic_ns()
    report = dict(component=args.component, pid=os.getpid(), returncode=int(result),
                  process_started_ns=started, tests_started_ns=getattr(barrier, 'started', None),
                  tests_ended_ns=ended, blocked_ip_connections=blocked,
                  tests=COMPONENTS[args.component])
    (args.output / (args.component + '.json')).write_text(json.dumps(report, indent=2))
    control.close()
    raise SystemExit(result or bool(blocked))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--component', choices=COMPONENTS)
    parser.add_argument('--control-fd', type=int)
    parser.add_argument('--frozen-scenario', type=Path)
    parser.add_argument('--sustained', action='store_true',
                        help='Run bounded actual component methods instead of fixture suites')
    parser.add_argument('--ticks', type=int, default=6)
    parser.add_argument('--tick-seconds', type=float, default=60)
    parser.add_argument('--event-interval-seconds', type=float, default=60)
    args = parser.parse_args()
    if args.sustained:
        if args.frozen_scenario is None:
            parser.error('--sustained requires --frozen-scenario')
        os.execv(sys.executable, [sys.executable, '-I',
            str(Path(__file__).with_name('validate_p17_sustained_components.py')),
            '--scenario', str(args.frozen_scenario), '--output', str(args.output),
            '--ticks', str(args.ticks), '--tick-seconds', str(args.tick_seconds),
            '--event-interval-seconds', str(args.event_interval_seconds)])
    if args.component:
        child(args)
    args.output.mkdir(parents=True, exist_ok=True)
    if args.frozen_scenario:
        scenario = json.loads(args.frozen_scenario.read_text())
        from pathlib import PureWindowsPath
        package = PureWindowsPath(scenario['package'])
        if package.drive:
            scenario['package'] = '/mnt/' + package.drive[0].lower() + '/' + '/'.join(package.parts[1:])
        else:
            scenario['package'] = str(args.frozen_scenario.parent / scenario['package'])
        scenario['initial_state'] = str(args.frozen_scenario.parent / scenario['initial_state'])
        scenario['events'] = [str(args.frozen_scenario.parent / scenario['events'][0])]
        frozen = args.output / 'single-frozen-event-scenario.json'
        frozen.write_text(json.dumps(scenario, indent=2))
        os.environ['P17_COEXIST_SCENARIO'] = str(frozen)
        os.environ['P17_COEXIST_OUTPUT'] = str(args.output)
    else:
        del COMPONENTS['portfolio_runtime']
    for name in ('OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'OMP_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
        os.environ[name] = '1'
    processes = []
    for name in COMPONENTS:
        parent, remote = socket.socketpair()
        parent.settimeout(120)
        log = (args.output / (name + '.log')).open('w')
        proc = subprocess.Popen([sys.executable, '-I', str(Path(__file__).resolve()),
                                 '--output', str(args.output), '--component', name,
                                 '--control-fd', str(remote.fileno())],
                                pass_fds=(remote.fileno(),), stdout=log, stderr=subprocess.STDOUT)
        remote.close()
        log.close()
        processes.append((name, proc, parent))
    try:
        for name, proc, control in processes:
            if control.recv(1) != b'R':
                raise RuntimeError(f'{name} failed before collection barrier; inspect its log')
        released = time.monotonic_ns()
        for _, _, control in processes:
            control.sendall(b'G')
        codes = {name: proc.wait(timeout=180) for name, proc, _ in processes}
        reports = [json.loads((args.output / (name + '.json')).read_text()) for name in COMPONENTS]
        common = min(r['tests_ended_ns'] for r in reports) - max(r['tests_started_ns'] for r in reports)
        report = dict(scope='simultaneous offline component fixture suites, not exact services or whole VM',
                      release_monotonic_ns=released, returncodes=codes,
                      common_test_interval_seconds=max(0, common) / 1e9,
                      components=reports)
        (args.output / 'coexistence.json').write_text(json.dumps(report, indent=2))
        print(json.dumps(report), flush=True)
        raise SystemExit(int(any(codes.values()) or common <= 0))
    finally:
        for _, proc, control in processes:
            control.close()
            if proc.poll() is None:
                proc.kill()
                proc.wait()


if __name__ == '__main__':
    main()
