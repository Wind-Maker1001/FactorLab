"""Offline real-package runtime admission measurement (Linux, installed FactorLab).

Run with a supported interpreter, not the host Python. --source-root selects the
runtime source for parent and probe subprocesses; --revision loads that commit's
migration module with git show. For a complete baseline, point --source-root at an
export of that same revision. Instrumentation replaces no runtime computation.
"""
import argparse
import ast
from contextlib import closing, contextmanager
from dataclasses import asdict
import importlib.util
import json
from pathlib import Path
import resource
import subprocess
import sys
import time


# Injected only into the probe subprocess. Boundary markers add O(stages) work;
# no per-line tracing or sampled filesystem/process polling is used.
PRELUDE = '''
import resource as _resource, time as _time
_measure_started = _time.perf_counter()
_measure_marks = []
def _measure_mark(name):
    _measure_marks.append((name, _time.perf_counter()))
_measure_mark('imports')
'''
EPILOGUE = '''
_measure_mark('finished')
_usage = _resource.getrusage(_resource.RUSAGE_SELF)
with open('/proc/self/io') as _stream:
    _io = dict((k, int(v)) for k, v in (line.split(':') for line in _stream))
with open(_measure_output, 'w') as _stream:
    json.dump(dict(marks=_measure_marks, cpu_user_s=_usage.ru_utime,
        cpu_system_s=_usage.ru_stime, max_rss_kib=_usage.ru_maxrss, io=_io), _stream)
'''


def instrument(source, output):
    tree = ast.parse(source)
    if 'package_probe' in source and 'requests' in source:
        tree.body = (ast.parse(PRELUDE).body + tree.body
            + ast.parse(f'_measure_output = {str(output)!r}\n' + EPILOGUE).body)
        return ast.unparse(ast.fix_missing_locations(tree))
    statements = ast.parse(PRELUDE).body
    for node in tree.body:
        text = ast.get_source_segment(source, node) or ''
        stage = None
        if text.startswith('strategy = LoadedStrategy'):
            stage = 'worker_loading'
        elif text.startswith('modules ='):
            stage = 'package_closure'
        elif text.startswith('stdlib ='):
            stage = 'stdlib_inventory'
        elif text.startswith('dependencies ='):
            stage = 'distributions'
        elif text.startswith('print('):
            stage = 'interpreter_stdlib_hash_and_serialize'
        elif text.startswith('strategy.close('):
            stage = 'worker_close'
        if stage:
            statements.extend(ast.parse(f'_measure_mark({stage!r})').body)
        statements.append(node)
    statements.extend(ast.parse(f'_measure_output = {str(output)!r}\n' + EPILOGUE).body)
    tree.body = statements
    return ast.unparse(ast.fix_missing_locations(tree))


def usage():
    result = {}
    for label, who in [('self', resource.RUSAGE_SELF), ('children', resource.RUSAGE_CHILDREN)]:
        value = resource.getrusage(who)
        result[label] = dict(user_s=value.ru_utime, system_s=value.ru_stime,
                             max_rss_kib=value.ru_maxrss, in_blocks=value.ru_inblock,
                             out_blocks=value.ru_oublock)
    return result


def package(root, number):
    from decimal import Decimal
    from factorlab.strategies.package import build_package, install_package
    from factorlab.strategies.protocol import StrategySpecV2
    source = root / f'source-{number}'
    source.mkdir()
    (source / 'strategy.py').write_text('''from decimal import Decimal
from factorlab.strategies.protocol import DecisionV2, StrategySpecV2
class Strategy:
    def __init__(self, account_id):
        self.account_id = account_id
    def describe(self):
        return StrategySpecV2(strategy_id='measurement', version='1',
            market='BINANCE_USDM', account_id=self.account_id, symbols=['BTCUSDT'],
            decision_kind='target_weights',
            data=dict(data_types=['closed_bar'], history_limit=1, historical_observations=False),
            schedule=dict(kind='interval', interval_seconds=60),
            state=dict(version='1', migration='preserve', from_versions=[]),
            capital=dict(currency='USDT', requested=Decimal('100')),
            execution=dict(order_types=['LIMIT'], time_in_force=['GTC'], shorting=False,
                fractional_quantities=True, reduce_only=False))
    def decide(self, event, state):
        return DecisionV2('target_weights', targets={'BTCUSDT': Decimal('.9')}, state=state)
''')
    fields = dict(strategy_id='measurement', version='1', market='BINANCE_USDM',
        account_id=f'offline-{number}', symbols=['BTCUSDT'], decision_kind='target_weights',
        data=dict(data_types=['closed_bar'], history_limit=1, historical_observations=False),
        schedule=dict(kind='interval', interval_seconds=60),
        state=dict(version='1', migration='preserve', from_versions=[]),
        capital=dict(currency='USDT', requested=Decimal('100')),
        execution=dict(order_types=['LIMIT'], time_in_force=['GTC'], shorting=False,
            fractional_quantities=True, reduce_only=False))
    spec = asdict(StrategySpecV2(**fields))
    spec['capital']['requested'] = str(spec['capital']['requested'])
    archive = root / f'package-{number}.zip'
    manifest = build_package(source, dict(schema_version=2, interface='FACTORLAB_DECISION_V2',
        strategy_id=spec['strategy_id'], strategy_version=spec['version'], market=spec['market'],
        account_id=spec['account_id'], symbols=spec['symbols'], execution_mode='target_weights',
        requirements={key: spec[key] for key in ('data', 'schedule', 'state', 'capital', 'execution')},
        code_commit='a' * 40, entrypoint='strategy:Strategy', files={'strategy.py': ''},
        configuration={'account_id': spec['account_id']}, dependencies=[], runtime_profile='lightweight',
        evidence={'offline': True}, migration='wait_flat'), archive)
    installed, _ = install_package(archive, root / 'strategy-releases')
    return installed, manifest


def load_migration(args):
    if args.revision is None:
        from factorlab.strategies import runtime_migration
        return runtime_migration
    source = subprocess.check_output(
        ['git', '-C', str(args.repository), 'show',
         args.revision + ':src/factorlab/strategies/runtime_migration.py'], text=True)
    spec = importlib.util.spec_from_loader('factorlab.strategies._measured_migration', loader=None)
    module = importlib.util.module_from_spec(spec)
    module.__package__ = 'factorlab.strategies'
    exec(compile(source, '<git:' + args.revision + '>', 'exec'), module.__dict__)
    return module


def measure(args, count, workspace):
    from factorlab.strategies.deployment import DeploymentStore
    from factorlab.strategies.loader import LoadedStrategy
    from factorlab.trading.storage import dumps
    from factorlab.integrations.binance_futures_trading import demo_runtime
    import fcntl
    root = workspace / str(count)
    root.mkdir(mode=0o700)
    migration = load_migration(args)
    # A stable active offline registry, without market credentials or event inputs.
    with closing(DeploymentStore(root / 'strategy-deployment.sqlite3')) as store:
        for index in range(count):
            installed, manifest = package(root, index)
            if args.previous_source_root is not None:
                from factorlab.trading.storage import decode
                script = ('import sys; sys.path.insert(0, ' + repr(str(args.previous_source_root)) + '); '
                    'from contextlib import closing; from factorlab.strategies.loader import LoadedStrategy; '
                    'from factorlab.trading.storage import dumps; '
                    'strategy=LoadedStrategy.from_strategy_package(sys.argv[1], trusted=True); '
                    'print(dumps(strategy.binding)); strategy.close()')
                runtime_binding = decode(json.loads(subprocess.check_output(
                    [str(args.previous_python), '-I', '-B', '-c', script, str(installed)], text=True)))
            else:
                with closing(LoadedStrategy.from_strategy_package(installed, trusted=True)) as strategy:
                    runtime_binding = strategy.binding
            owner = f'measurement-{index}'
            store.register_instance(dict(market='BINANCE_USDM', account_id=f'offline-{index}',
                instance_id=owner, allocation_id=owner, strategy_id='measurement'))
            store.register_package(manifest)
            store.db.execute('UPDATE instance_deployment SET active=?,stable=? WHERE instance_id=?',
                (manifest['package_id'], manifest['package_id'], owner))
            store.db.execute('INSERT INTO instance_runtime_bindings VALUES(?,?,?)',
                (owner, manifest['package_id'], dumps(runtime_binding)))
            store.db.commit()
    records, lock_records = [], []
    original_output = subprocess.check_output
    original_lock = demo_runtime.operator_lock

    def measured_output(command, *positional, **keywords):
        command = list(command)
        if '-c' in command and any(marker in command[command.index('-c') + 1]
                for marker in ('LoadedStrategy', 'package_probe')):
            output = root / f'probe-{len(records)}.json'
            offset = command.index('-c') + 1
            is_batch = 'package_probe' in command[offset] and 'requests' in command[offset]
            command[offset] = instrument(command[offset], output)
            if args.source_root is not None:
                command[offset] = ('import sys; sys.path.insert(0, '
                    + repr(str(args.source_root)) + ')\n' + command[offset])
            started = time.perf_counter()
            result = original_output(command, *positional, **keywords)
            if is_batch:
                from factorlab.trading.storage import decode
                payload = decode(json.loads(result))
                if not payload['immutable']:
                    records.append(dict(wall_s=time.perf_counter() - started, python=command[0],
                                        environment_scans=0, packages=0, publication_preflight=True))
                    return result
            record = json.loads(output.read_text())
            record['wall_s'] = time.perf_counter() - started
            record['python'] = command[0]
            record['environment_scans'] = 1
            if is_batch:
                record['timings'] = payload['timings']
                record['packages'] = len(payload['packages'])
            else:
                record['packages'] = 1
            records.append(record)
            return result
        return original_output(command, *positional, **keywords)

    @contextmanager
    def measured_lock(path, **options):
        with original_lock(path, **options):
            started = time.perf_counter()
            # The actual service uses a nonblocking owner lock, so measure refusal,
            # not an invented waiting queue or a synthetic service sleep.
            with (path / 'session.lock').open('a') as contender:
                try:
                    fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    refused = True
                else:
                    refused = False
                    fcntl.flock(contender, fcntl.LOCK_UN)
            try:
                yield
            finally:
                lock_records.append(dict(held_s=time.perf_counter() - started,
                    service_owner_attempt_refused=refused))

    before = usage()
    subprocess.check_output = measured_output
    demo_runtime.operator_lock = measured_lock
    started = time.perf_counter()
    try:
        options = {} if args.revision is not None else dict(
            previous_source=args.previous_source_root or args.source_root)
        admitted = migration.migrate(root, args.previous_python, market='binance', **options)
    finally:
        wall = time.perf_counter() - started
        subprocess.check_output = original_output
        demo_runtime.operator_lock = original_lock
    after = usage()
    for scope in after:
        for key in ('user_s', 'system_s', 'in_blocks', 'out_blocks'):
            after[scope][key] -= before[scope][key]
    return dict(instances=count, revision=args.revision or 'installed', python=sys.executable,
        previous_python=str(args.previous_python), previous_source_root=str(args.previous_source_root or args.source_root),
        candidate_source_root=str(args.source_root), wall_s=wall, usage=after,
        owner_lock=lock_records, probe_processes=len(records), probes=records,
        admitted=admitted, state_root=str(root),
        database_checks_and_parent_overhead_s=wall - sum(row['wall_s'] for row in records),
        disk_bytes=sum(path.stat().st_size for path in root.rglob('*') if path.is_file()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repository', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--source-root', type=Path, help='Source directory containing factorlab; used by parent and all probe subprocesses')
    parser.add_argument('--previous-source-root', type=Path, help='Explicit old source artifact for a distinct-runtime comparison')
    parser.add_argument('--revision', help='Use exact migration source from this git revision')
    parser.add_argument('--previous-python', type=Path, default=Path(sys.executable))
    parser.add_argument('--counts', type=int, nargs='+', default=[1, 4, 16])
    parser.add_argument('--workspace', type=Path, required=True, help='New directory on a Linux filesystem')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.source_root is not None:
        args.source_root = args.source_root.resolve(strict=True)
        sys.path.insert(0, str(args.source_root))
    args.workspace.mkdir(mode=0o700)
    results = []
    for count in args.counts:
        results.append(measure(args, count, args.workspace))
        args.output.write_text(json.dumps(results, indent=2) + '\n')
        print(json.dumps({'instances': count, 'wall_s': results[-1]['wall_s'],
            'probe_processes': results[-1]['probe_processes']}), flush=True)


if __name__ == '__main__':
    main()
