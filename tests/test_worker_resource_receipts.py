import json
import os
from pathlib import Path
import subprocess
import sys
from datetime import datetime

import pytest

from factorlab.trading.storage import decode, dumps
from factorlab.strategies import worker


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'src'
WORKER = SOURCE / 'factorlab' / 'strategies' / 'worker.py'


def invoke(tmp_path, body, *, raw=None):
    (tmp_path / 'entry.py').write_text(body, encoding='utf-8')
    request = dict(
        manifest=dict(file='entry.py', **{'class': 'Strategy'}, parameters={},
                      runtime_profile='lightweight'),
        operation='decide', event={'symbol': 'TEST', 'private_input': 'SECRET'},
        state={'private_state': 'SECRET'},
    )
    # Match the isolated worker contract without inheriting credentials or handles.
    env = {key: os.environ[key] for key in ('SYSTEMROOT', 'WINDIR') if key in os.environ}
    result = subprocess.run(
        [sys.executable, '-I', str(WORKER), str(SOURCE), str(tmp_path)],
        input=json.dumps(request) if raw is None else raw,
        text=True, capture_output=True, env=env, close_fds=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert result.stderr == ''
    return decode(json.loads(result.stdout))


@pytest.mark.skipif(sys.platform != 'win32' or sys.version_info < (3, 14),
                    reason='Windows Python 3.14 native-call audit events')
def test_memory_receipts_do_not_allow_strategy_native_calls(tmp_path):
    response = invoke(tmp_path, STRATEGY.replace(
        "return Decision(state={'count': 1})",
        "import sys\n"
        "        worker = sys.modules['__main__']\n"
        "        counters = worker._MemoryCounters()\n"
        "        worker._memory_api(worker._process_handle, worker.ctypes.byref(counters), "
        "worker.ctypes.sizeof(counters))",
    ))
    assert response['error'] == 'PermissionError: strategy external IO denied'
    memory = response['telemetry']['stages'][-1]['process_memory_after']
    assert memory['working_set_bytes'] > 0
    assert memory['private_committed_bytes'] > 0


def test_nested_decision_resource_stage(tmp_path):
    response = invoke(tmp_path, STRATEGY.replace(
        "return Decision(state={'count': 1})",
        "from factorlab.strategies.resource_measurement import stage\n"
        "        with stage('synthetic_feature_construction'):\n"
        "            return Decision(state={'count': 1})",
    ))
    assert response['value']['state'] == {'count': 1}
    stages = {entry['name']: entry for entry in response['telemetry']['stages']}
    outer = stages['execute_decision']
    inner = stages['synthetic_feature_construction']
    assert outer['start_monotonic_ns'] <= inner['start_monotonic_ns']
    assert inner['end_monotonic_ns'] <= outer['end_monotonic_ns']
    assert inner['process_memory_after'] is not None


def test_linux_resident_memory_units_and_rewind():
    from io import StringIO

    stream = StringIO('1000-2000 ---p 00000000 00:00 0 [rollup]\n'
                      'Rss: 100 kB\nPss: 75 kB\nPrivate_Clean: 12 kB\n'
                      'Private_Dirty: 20 kB\nPrivate_Hugetlb: 16 kB\n')
    expected = dict(rss_bytes=102400, pss_bytes=76800, uss_bytes=32768)
    assert worker._linux_resident_memory(stream) == expected
    assert worker._linux_resident_memory(stream) == expected


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux proc accounting')
def test_linux_accounting_does_not_allow_strategy_proc_access(tmp_path):
    response = invoke(tmp_path, STRATEGY.replace(
        "return Decision(state={'count': 1})",
        "try:\n"
        "            open('/proc/self/smaps_rollup').read()\n"
        "        except PermissionError:\n"
        "            return Decision(state={'denied': True})\n"
        "        raise AssertionError('strategy obtained proc access')",
    ))
    assert response['value']['state'] == {'denied': True}
    memory = response['telemetry']['stages'][-1]['process_memory_after']
    assert memory['rss_bytes'] >= memory['pss_bytes'] >= memory['uss_bytes'] > 0
    assert memory['peak_rss_bytes'] > 0


def test_resource_observer_restores_after_failure():
    from factorlab.strategies.resource_measurement import observe, stage

    receipt = worker._ResourceReceipt()
    with pytest.raises(ValueError, match='synthetic failure'):
        with observe(receipt), stage('failed_nested_stage'):
            raise ValueError('synthetic failure')
    with stage('outside_worker'):
        pass
    assert [entry['name'] for entry in receipt.stages] == ['failed_nested_stage']


def check_receipt(response, names):
    receipt = response['telemetry']
    assert 'SECRET' not in json.dumps(receipt)
    entry = receipt['entry']
    assert entry['label'] == 'python_worker_after_stdlib_imports'
    assert datetime.fromisoformat(entry['timestamp_utc']).utcoffset().total_seconds() == 0
    previous = entry['monotonic_ns']
    assert [stage['name'] for stage in receipt['stages']] == names
    for stage in receipt['stages']:
        assert previous <= stage['start_monotonic_ns'] <= stage['end_monotonic_ns']
        assert stage['duration_ns'] == stage['end_monotonic_ns'] - stage['start_monotonic_ns']
        assert datetime.fromisoformat(stage['start_utc']).utcoffset().total_seconds() == 0
        assert datetime.fromisoformat(stage['end_utc']).utcoffset().total_seconds() == 0
        previous = stage['end_monotonic_ns']
    usage = receipt['resources']
    assert usage['scope'] == 'child_process_self_since_process_start'
    assert usage['cpu_total_seconds'] > 0
    fields = ('cpu_user_seconds', 'cpu_system_seconds', 'minor_faults', 'major_faults', 'max_rss')
    if sys.platform == 'win32':
        assert usage['resource_available'] is False
    if usage['resource_available']:
        assert all(usage[field] >= 0 for field in fields)
        assert usage['max_rss'] > 0
        assert usage['max_rss_unit'] in ('KiB', 'bytes', 'platform_native')
        assert usage['cpu_user_seconds'] >= entry['cpu_user_seconds']
        assert usage['cpu_system_seconds'] >= entry['cpu_system_seconds']
    else:
        assert all(usage[field] is None for field in fields)
        assert usage['max_rss_unit'] is None


STRATEGY = '''
from factorlab.strategies.protocol import StrategySpec, Decision
class Strategy:
    def describe(self):
        return StrategySpec('test', '1', 'target', ['TEST'], [60], ['closed_bar'])
    def decide(self, event, state):
        print('suppressed strategy output')
        return Decision(state={'count': 1})
'''


def test_loader_retains_only_latest_worker_receipt_without_changing_decision(tmp_path):
    from factorlab.strategies.loader import LoadedStrategy

    source = tmp_path / 'entry.py'
    source.write_text(STRATEGY, encoding='utf-8')
    strategy = LoadedStrategy(source, trusted=True, class_name='Strategy', version='1')
    try:
        discovery = strategy.last_worker_receipt
        assert discovery['operation'] == 'describe'
        decision = strategy.decide({'symbol': 'TEST'}, {})
        receipt = strategy.last_worker_receipt
        assert decision.state == {'count': 1}
        assert receipt['operation'] == 'decide'
        assert receipt['pid'] != discovery['pid']
        assert receipt['requested_monotonic_ns'] <= receipt['spawn_requested_monotonic_ns']
        assert receipt['spawn_requested_monotonic_ns'] <= receipt['spawned_monotonic_ns']
        assert receipt['spawned_monotonic_ns'] <= receipt['reaped_monotonic_ns']
        assert receipt['telemetry']['resources']['cpu_total_seconds'] > 0
    finally:
        strategy.close()


def test_loader_persists_each_concurrent_invocation(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from factorlab.strategies.loader import LoadedStrategy
    monitor = tmp_path / 'monitor'
    monkeypatch.setenv('FACTORLAB_WORKER_RECEIPT_DIR', str(monitor))
    monkeypatch.setenv('FACTORLAB_STRATEGY_WORKER_POOL_MAX', '2')
    source = tmp_path / 'entry.py'
    source.write_text(STRATEGY, encoding='utf-8')
    strategy = LoadedStrategy(source, trusted=True, class_name='Strategy', version='1')
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: strategy.decide({'symbol': 'TEST', 'secret': 'SECRET'}, {}), range(6)))
        rows = [json.loads(line) for line in (monitor / 'worker-receipts.jsonl').read_text().splitlines()]
        assert len(results) == 6
        assert len(rows) == 7
        assert len({(row['parent_pid'], row['requested_monotonic_ns']) for row in rows}) == 7
        assert all(row['outcome'] == 'succeeded' and row['returncode'] == 0 for row in rows)
        assert 'SECRET' not in json.dumps(rows)
    finally:
        strategy.close()


def test_receipt_file_serializes_multiple_processes(tmp_path):
    script = ('import sys; sys.path.insert(0, sys.argv[1]); '
              'from factorlab.integrations.binance_futures_trading.demo_cloud_monitor import record_worker_receipt; '
              'from time import time; '
              '[record_worker_receipt(sys.argv[2], dict(observed_at=time(), writer=sys.argv[3], sequence=i)) for i in range(20)]')
    processes = [subprocess.Popen([sys.executable, '-I', '-c', script, str(SOURCE), str(tmp_path), str(i)],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for i in range(2)]
    for process in processes:
        stdout, stderr = process.communicate(timeout=30)
        assert process.returncode == 0, stderr
    rows = [json.loads(line) for line in (tmp_path / 'worker-receipts.jsonl').read_text().splitlines()]
    assert {(row['writer'], row['sequence']) for row in rows} == {(str(p), i) for p in range(2) for i in range(20)}
    assert len(rows) == 40


def test_loader_retains_timeout_reap_receipt(tmp_path):
    from factorlab.strategies.loader import LoadedStrategy, StrategyWorkerError

    source = tmp_path / 'entry.py'
    source.write_text(STRATEGY.replace(
        "return Decision(state={'count': 1})", 'while True: pass'), encoding='utf-8')
    strategy = LoadedStrategy(source, trusted=True, class_name='Strategy', version='1')
    strategy.timeout = 0.5
    try:
        with pytest.raises(StrategyWorkerError, match='timed out'):
            strategy.decide({'symbol': 'TEST'}, {})
        receipt = strategy.last_worker_receipt
        assert receipt['outcome'] == 'failed'
        assert receipt['returncode'] is not None
        assert receipt['spawned_monotonic_ns'] <= receipt['reaped_monotonic_ns']
        assert receipt['reaped_monotonic_ns'] <= receipt['completed_monotonic_ns']
        assert receipt['telemetry'] is None
    finally:
        strategy.close()


def test_loader_retains_failed_decision_receipt(tmp_path):
    from factorlab.strategies.loader import LoadedStrategy, StrategyWorkerError

    source = tmp_path / 'entry.py'
    source.write_text(STRATEGY.replace(
        "return Decision(state={'count': 1})", "raise ValueError('expected failure')"),
        encoding='utf-8')
    strategy = LoadedStrategy(source, trusted=True, class_name='Strategy', version='1')
    try:
        with pytest.raises(StrategyWorkerError, match='expected failure'):
            strategy.decide({'symbol': 'TEST'}, {})
        receipt = strategy.last_worker_receipt
        assert receipt['operation'] == 'decide'
        assert receipt['outcome'] == 'failed'
        assert receipt['returncode'] == 0
        assert receipt['spawned_monotonic_ns'] <= receipt['reaped_monotonic_ns']
        assert receipt['reaped_monotonic_ns'] <= receipt['completed_monotonic_ns']
        assert receipt['telemetry']['stages'][-2]['name'] == 'execute_decision'
    finally:
        strategy.close()


@pytest.mark.parametrize('failure', [False, True])
def test_actual_worker_success_and_execution_failure(tmp_path, failure):
    body = STRATEGY
    if failure:
        body = body.replace("return Decision(state={'count': 1})", "raise ValueError('expected failure')")
    response = invoke(tmp_path, body)
    if failure:
        assert response['error'] == 'ValueError: expected failure'
        assert 'value' not in response
    else:
        assert response['value']['state'] == {'count': 1}
        assert 'error' not in response
    check_receipt(response, ['framework_imports', 'request_decode',
                            'prepare_runtime_dependencies', 'package_module_load',
                            'execute_decision', 'response_payload_serialization'])


def test_decode_failure_receipt(tmp_path):
    response = invoke(tmp_path, '', raw='{')
    assert response['error'].startswith('JSONDecodeError:')
    check_receipt(response, ['framework_imports', 'request_decode',
                            'response_payload_serialization'])


@pytest.mark.parametrize('extra', [0, 1])
def test_payload_boundary_and_single_serialization(capsys, extra):
    limit = worker._MAX_MESSAGE_BYTES
    overhead = len(dumps(dict(value='')))
    response = dict(value='x' * (limit - overhead + extra))
    payload_calls = []

    def counted_dumps(value):
        if value is response:
            payload_calls.append(value)
        return dumps(value)

    worker._write_response(response, counted_dumps, worker._ResourceReceipt())
    output = capsys.readouterr().out
    assert len(payload_calls) == 1
    assert len(output) <= limit
    result = decode(json.loads(output))
    assert result['error'] == 'ValueError: strategy response exceeds size limit'
    assert 'value' not in result
    assert result['telemetry']['stages'][-1]['name'] == 'response_payload_serialization'


def test_actual_worker_oversized_response(tmp_path):
    response = invoke(tmp_path, STRATEGY.replace(
        "return Decision(state={'count': 1})",
        "return Decision(state={'large': 'x' * (4 * 1024 * 1024)})"))
    assert response['error'] == 'ValueError: strategy response exceeds size limit'
    assert 'value' not in response
    check_receipt(response, ['framework_imports', 'request_decode',
                            'prepare_runtime_dependencies', 'package_module_load',
                            'execute_decision', 'response_payload_serialization'])


def test_guard_failure_receipt(tmp_path):
    response = invoke(tmp_path, STRATEGY.replace(
        "return Decision(state={'count': 1})", "open('forbidden-write', 'w')"))
    assert response['error'] == 'PermissionError: strategy filesystem access denied'
    check_receipt(response, ['framework_imports', 'request_decode',
                            'prepare_runtime_dependencies', 'package_module_load',
                            'execute_decision', 'response_payload_serialization'])
