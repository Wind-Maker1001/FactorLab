"""Exercise an installed research wheel without importing research source code.

Run with an explicit installed interpreter and a fresh work directory. An
existing manifest may be supplied instead of the controlled synthetic replay.
Each command retains stdout/stderr and Windows process peak working set. No
market rows or local filesystem paths are suitable for public redistribution.
"""
import argparse
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import subprocess
from time import perf_counter


def save(path, value):
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.write('\n')


def invoke(python, output, label, arguments, *, expected_exit=0):
    memory_path = output / (label + '.memory.json')
    wrapper = (
        "import ctypes,json,os,runpy,sys\n"
        "memory_path=sys.argv.pop(1)\n"
        "sys.argv[0]='factorlab-research'\n"
        "try:\n runpy.run_module('factorlab.experiments.research_batch',run_name='__main__')\n"
        "finally:\n"
        " peak=None\n"
        " if os.name=='nt':\n"
        "  class Counters(ctypes.Structure):\n"
        "   _fields_=[('cb',ctypes.c_ulong),('faults',ctypes.c_ulong)]+[(n,ctypes.c_size_t) for n in "
        "('peak','working','paged_peak','paged','nonpaged_peak','nonpaged','pagefile','pagefile_peak')]\n"
        "  c=Counters(); c.cb=ctypes.sizeof(c)\n"
        "  api=ctypes.WinDLL('psapi',use_last_error=True).GetProcessMemoryInfo\n"
        "  api.argtypes=[ctypes.c_void_p,ctypes.c_void_p,ctypes.c_ulong]\n"
        "  if not api(ctypes.c_void_p(-1),ctypes.byref(c),c.cb): raise ctypes.WinError(ctypes.get_last_error())\n"
        "  peak=c.peak\n"
        " with open(memory_path,'x') as f: json.dump({'peak_working_set_bytes':peak},f)\n"
    )
    command = [str(python), '-I', '-c', wrapper, str(memory_path), *arguments]
    start = perf_counter()
    stdout_path, stderr_path = output / (label + '.json'), output / (label + '.stderr.txt')
    with stdout_path.open('xb') as stdout, stderr_path.open('xb') as stderr:
        with subprocess.Popen(command, stdout=stdout, stderr=stderr, cwd=output) as process:
            code = process.wait()
    peak = json.loads(memory_path.read_text())['peak_working_set_bytes']
    measurement = dict(command=[str(python), '-I', '-m', 'factorlab.experiments.research_batch', *arguments],
                       exit_code=code, elapsed_seconds=perf_counter() - start,
                       stdout_bytes=stdout_path.stat().st_size,
                       stderr_bytes=stderr_path.stat().st_size,
                       peak_working_set_bytes=peak, peak_scope='CLI_PROCESS_ONLY',
                       stdout=str(stdout_path), stderr=str(stderr_path))
    save(output / (label + '.measurement.json'), measurement)
    if code != expected_exit:
        raise RuntimeError(f'{label}: expected exit {expected_exit}, got {code}; see {stderr_path}')
    return json.loads(stdout_path.read_text(encoding='utf-8'))


def controlled_manifest(work, commit):
    """Deterministic synthetic inputs; the registered allocation engine really runs."""
    inputs = work / 'inputs'
    inputs.mkdir()
    definition = dict(schema_version=1, qualification='CONDITIONAL_SYNTHETIC',
                      timestamp_semantics='INTERVAL_START',
                      protocol=dict(methods=['equal', 'minimum_variance'], lookback=10,
                                    rebalance_every=5, bootstrap_paths=32, seed=2206))
    metadata = dict(account_id='controlled-offline', currency='USD', calendar='UTC_CONTINUOUS',
                    return_period='daily', evidence_status='SYNTHETIC')
    strategies = [dict(metadata, strategy_id=name, version='1') for name in ('a', 'b')]
    origin = datetime(2025, 1, 1, tzinfo=timezone.utc)
    observations = []
    for index in range(80):
        start = origin + timedelta(days=index)
        observations.append(dict(timestamp=start.isoformat(),
                                 available_at=(start + timedelta(days=1)).isoformat(),
                                 **{'a@1': .001 + .009 * math.sin(index * .73),
                                    'b@1': -.0002 + .007 * math.cos(index * .39)}))
    save(inputs / 'definition.json', definition)
    save(inputs / 'data.json', dict(schema_version=1, strategies=strategies,
                                   observations=observations))
    task = dict(id='controlled-allocation', entry='cross_strategy', parameters={},
                inputs=dict(definition='definition.json', data='data.json'), device='cpu',
                memory_budget_mb=1024, gpu_memory_limit_mb=None, timeout_seconds=120,
                outputs=['definition.json', 'study.json'])
    path = inputs / 'manifest.json'
    save(path, dict(schema_version=1, commit=commit, timeout_seconds=180,
                    budget_cu=0, tasks=[task]))
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--python', required=True, type=Path)
    parser.add_argument('--commit', required=True)
    parser.add_argument('--work', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--manifest', type=Path)
    parser.add_argument('--existing-tracker', action='append', type=Path, default=[])
    parser.add_argument('--existing-state', action='append', type=Path, default=[])
    args = parser.parse_args()
    args.work.mkdir(parents=True, exist_ok=False)
    args.output.mkdir(parents=True, exist_ok=False)
    args.output = args.output.resolve()
    capabilities = invoke(args.python, args.output, 'capabilities', ['capabilities', '--json'])
    assert {'cross_strategy', 'model_drift', 'market_economics'} <= {
        item['entry'] for item in capabilities['entries']}
    for entry in ('cross_strategy', 'model_drift', 'market_economics'):
        invoke(args.python, args.output, 'describe-' + entry, ['describe', entry, '--json'])
    manifest = args.manifest.resolve() if args.manifest else controlled_manifest(args.work, args.commit).resolve()
    invoke(args.python, args.output, 'validate', ['validate', '--manifest', str(manifest), '--json'])
    invoke(args.python, args.output, 'plan', ['plan', '--manifest', str(manifest), '--json'])
    run = (args.work / 'run').resolve()
    invoke(args.python, args.output, 'local', ['local', '--manifest', str(manifest), '--output', str(run)])
    state = invoke(args.python, args.output, 'status', ['status', '--source', str(run), '--json'])
    assert state['state'] == 'SUCCEEDED'
    tracker = run / 'tracker'
    page = invoke(args.python, args.output, 'results', ['results', '--tracker', str(tracker), '--limit', '2', '--json'])
    records = page['records']
    assert records
    first = records[0]['run_id']
    invoke(args.python, args.output, 'result', ['result', first, '--tracker', str(tracker), '--json'])
    invoke(args.python, args.output, 'reproduce', ['reproduce', first, '--tracker', str(tracker), '--json'])
    if len(records) >= 2:
        comparison = invoke(args.python, args.output, 'incomparable',
                            ['compare', '--tracker', str(tracker), '--run-id', first,
                             '--run-id', records[1]['run_id'], '--json'])
        assert comparison['comparable'] is False
    for index, root in enumerate(args.existing_tracker):
        invoke(args.python, args.output, f'existing-results-{index}',
               ['results', '--tracker', str(root.resolve()), '--limit', '5', '--json'])
    for index, root in enumerate(args.existing_state):
        invoke(args.python, args.output, f'existing-state-{index}',
               ['status', '--source', str(root.resolve()), '--json'])
    save(args.output / 'acceptance.json', dict(
        commit=args.commit, manifest=str(manifest), runner_directory=str(run),
        tracker=str(tracker), actual_registered_execution=True,
        input_qualification='EXPLICIT_MANIFEST' if args.manifest else 'CONDITIONAL_SYNTHETIC',
        claims=['CLI/Runner integration only; synthetic returns are not financial evidence']))


if __name__ == '__main__':
    main()
