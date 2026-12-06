"""Measure independent accounts through the existing installed Research Runner."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path
from time import perf_counter

from factorlab.experiments.research_dispatch import dispatch
from factorlab.experiments.research_selection import probe_resources
from factorlab.experiments.research_tasks import load_manifest, input_path
from factorlab.experiments.strategy_package_workloads import admission_bytes, validate_inputs
from factorlab.strategies.package import read_package


def _run(arguments):
    manifest, output = arguments
    stage_started = perf_counter()
    result = dispatch(Path(manifest), Path(output))
    dispatch_seconds = perf_counter() - stage_started
    if result['state'] != 'SUCCEEDED':
        raise RuntimeError('Measured Research Runner dispatch failed: ' + str(output))
    submission = load_manifest(manifest)
    study = json.loads((Path(output) / 'local' / submission['tasks'][0]['id'] / 'study.json').read_text(encoding='utf-8'))
    return dict(elapsed_seconds=dispatch_seconds, account={
        key: study[key] for key in ('final_nav', 'final_cash', 'final_available_cash', 'trades', 'rejections')},
        replay_performance=study['performance'])


def measure(manifest_path, output, *, copies=2, workers=2):
    """Compare identical independent accounts, not different financial contracts."""
    if type(copies) is not int or not 2 <= copies <= 16 or type(workers) is not int or not 1 <= workers <= copies:
        raise ValueError('copies must lie in [2,16], workers in [1,copies]')
    manifest_path = Path(manifest_path).resolve()
    manifest = load_manifest(manifest_path)
    if len(manifest['tasks']) != 1 or manifest['tasks'][0]['entry'] != 'strategy_package_replay':
        raise ValueError('Measurement requires one generic package task')
    inputs = {name: input_path(manifest_path.parent, value) for name, value in manifest['tasks'][0]['inputs'].items()}
    _, release, _ = validate_inputs(inputs)
    required_memory = admission_bytes(inputs) * workers
    if required_memory > probe_resources(include_gpu=False)['host_available_bytes']:
        raise ValueError('Independent account workers exceed available host memory')
    _, payloads = read_package(release)
    source_lines = sum(len(data.decode('utf-8').splitlines()) for name, data in payloads.items() if name.endswith('.py'))
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    started = perf_counter()
    sequential = [_run((str(manifest_path), str(output / ('sequential-' + str(i))))) for i in range(copies)]
    sequential_seconds = perf_counter() - started
    started = perf_counter()
    with ProcessPoolExecutor(max_workers=workers) as pool:
        parallel = list(pool.map(_run, [(str(manifest_path), str(output / ('parallel-' + str(i)))) for i in range(copies)]))
    parallel_seconds = perf_counter() - started
    expected = sequential[0]['account']
    if any(run['account'] != expected for run in sequential + parallel):
        raise ValueError('Identical independent accounts produced different financial results')
    result = dict(schema_version=1, copies=copies, workers=workers,
        source_lines=source_lines, declared_input_files=len(inputs),
        submission_files=1, sequential_seconds=sequential_seconds,
        parallel_seconds=parallel_seconds, speedup=sequential_seconds / parallel_seconds,
        parallel_efficiency=sequential_seconds / parallel_seconds / workers,
        sequential=sequential, parallel=parallel,
        protocol='identical package, data, fees, calendar and cash; independent accounts and Tracker stores',
        original_strategy_replay_comparison='NOT_COMPARABLE: legacy weekly eight-symbol provider and quantity-delta LIMIT packages are different execution contracts')
    (output / 'performance.json').write_text(json.dumps(result, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--copies', type=int, default=2)
    parser.add_argument('--workers', type=int, default=2)
    args = parser.parse_args()
    print(json.dumps(measure(args.manifest, args.output, copies=args.copies, workers=args.workers)))


if __name__ == '__main__':
    main()
