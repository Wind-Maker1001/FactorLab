"""Trusted-local variant preparation over existing packages and Research Runner.

Constructor configurations are package inputs. Financial scenarios remain ordinary
replay definitions. Every declared attempt survives preparation and execution.
"""
from concurrent.futures import ProcessPoolExecutor, as_completed
from copy import deepcopy
from dataclasses import asdict
import json
from pathlib import Path
import re
import shutil
from time import perf_counter

from factorlab._filesystem import save
from factorlab.strategies.package import build_package, install_package


def prepare_study(source, manifest_factory, candidates, inputs, output, *, commit,
                  memory_budget_mb=1024, timeout_seconds=3600):
    """Freeze candidates and build packages using a trusted Python manifest factory.

    Each candidate supplies ``candidate_id``, ``configuration``, ``coordinates``
    and ``selectable``. Optional ``experiment`` replaces top-level replay sections
    (account/window/execution/evaluation/data/output_level), never strategy code.
    The factory receives a caller-owned configuration and returns an existing V2
    manifest with matching requirements. It is not a submitted Runner callable.
    """
    from factorlab.strategies.loader import runtime_identity
    from factorlab.experiments.research_tasks import relative_path

    candidates = deepcopy(list(candidates))
    ids = [item['candidate_id'] for item in candidates]
    if not ids or len(set(ids)) != len(ids) or any(
            not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,79}', name)
            for name in ids):
        raise ValueError('nonempty distinct portable candidate IDs required')
    for item in candidates:
        if not isinstance(item['configuration'], dict) or not isinstance(item['coordinates'], dict):
            raise ValueError('candidate configuration and coordinates must be objects')
        if type(item['selectable']) is not bool:
            raise ValueError('candidate selectable must be boolean')
        if set(item.get('experiment', {})) - {
                'account', 'window', 'execution', 'evaluation', 'data', 'output_level'}:
            raise ValueError('experiment may replace only replay financial sections')
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    (output / 'shared').mkdir()
    (output / 'definitions').mkdir()
    (output / 'archives').mkdir()
    base_definition = json.loads(Path(inputs['definition']).read_text(encoding='utf-8'))
    shared = {}
    for name, path in inputs.items():
        if name == 'definition':
            continue
        relative_path(name)
        destination = Path('shared') / (name + Path(path).suffix)
        shutil.copyfile(path, output / destination)
        shared[name] = destination.as_posix()
    runtime = runtime_identity()
    plan = dict(schema_version=1, commit=commit, component_runtime_sha256=runtime,
                candidates=[dict(item, status='UNFINISHED', reason='NOT_PREPARED') for item in candidates])
    save(output / 'study-plan.json', plan)
    for record in plan['candidates']:
        try:
            manifest = deepcopy(manifest_factory(deepcopy(record['configuration'])))
            if manifest['code_commit'] != commit:
                raise ValueError('manifest source commit differs from study commit')
            manifest['evidence']['component_runtime_sha256'] = runtime
            built = build_package(source, manifest, output / 'archives' / (record['candidate_id'] + '.zip'))
            install_package(output / 'archives' / (record['candidate_id'] + '.zip'), output / 'releases')
            definition = deepcopy(base_definition)
            definition.update(deepcopy(record.get('experiment', {})))
            definition['package_id'] = built['package_id']
            definition_path = 'definitions/' + record['candidate_id'] + '.json'
            save(output / definition_path, definition)
            task = dict(id=record['candidate_id'], entry='strategy_package_replay', parameters={},
                        inputs=dict(shared, definition=definition_path), device='cpu',
                        memory_budget_mb=memory_budget_mb, gpu_memory_limit_mb=None,
                        timeout_seconds=timeout_seconds, outputs=['definition.json', 'study.json'])
            submission = dict(schema_version=1, commit=commit, timeout_seconds=timeout_seconds,
                              budget_cu=0, tasks=[task])
            filename = record['candidate_id'] + '.json'
            save(output / filename, submission)
            record.update(package_id=built['package_id'], manifest=filename,
                          status='UNFINISHED', reason='PREPARED')
        except Exception as error:
            record.update(status='NOT_COMPUTABLE', reason=type(error).__name__ + ': ' + str(error))
        save(output / 'study-plan.json', plan)
    return plan


def _dispatch_candidate(arguments):
    manifest, output = arguments
    from factorlab.experiments.research_dispatch import dispatch
    started = perf_counter()
    try:
        report = dispatch(manifest, output)
        outcome = report['local'].get('outcomes', [{}])[0]
        state = outcome.get('state', report['state'])
        result = dict(status='COMPLETED' if state == 'SUCCEEDED' else
                      'UNFINISHED' if state == 'NOT_STARTED' else 'FAILED',
                      runner_state=state, elapsed_seconds=perf_counter() - started)
        if result['status'] != 'COMPLETED':
            result['reason'] = (outcome.get('reason') or outcome.get('error')
                                or report['local'].get('error') or report.get('error') or state)
        if 'tracker' in outcome:
            result['tracker'] = outcome['tracker']
        return result
    except Exception as error:
        return dict(status='FAILED', reason=type(error).__name__ + ': ' + str(error),
                    elapsed_seconds=perf_counter() - started)


def run_study(plan_path, output, *, workers=1):
    """Execute independent existing Runner dispatches with aggregate RAM admission.

    The existing research persistent worker remains package/run-local. No account,
    checkpoint or order state is passed between candidate processes.
    """
    from factorlab.strategies.loader import runtime_identity
    from factorlab.experiments.research_tasks import load_manifest, input_path
    from factorlab.experiments.research_workloads import admission_task
    from factorlab.experiments.research_selection import probe_resources, select_task

    if type(workers) is not int or workers < 1:
        raise ValueError('positive worker count required')
    plan_path = Path(plan_path).resolve()
    plan = json.loads(plan_path.read_text(encoding='utf-8'))
    if plan['component_runtime_sha256'] != runtime_identity():
        raise ValueError('prepared study component runtime differs from installed runtime')
    root = plan_path.parent
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    report = deepcopy(plan)
    prepared = []
    resources = probe_resources(include_gpu=False)
    reservations = []
    for record in report['candidates']:
        if record['status'] == 'NOT_COMPUTABLE':
            continue
        try:
            manifest_path = input_path(root, record['manifest'])
            manifest = load_manifest(manifest_path)
            task = admission_task(manifest['tasks'][0], root)
            select_task(task, resources)
            reservations.append(int(task['memory_budget_mb'] * 1024 ** 2))
            prepared.append((record, manifest_path))
        except Exception as error:
            record.update(status='NOT_COMPUTABLE', reason=type(error).__name__ + ': ' + str(error))
    required = sum(sorted(reservations, reverse=True)[:workers])
    if required > resources['host_available_bytes']:
        for record, _ in prepared:
            record.update(status='UNFINISHED', reason='AGGREGATE_MEMORY_BUDGET')
        prepared = []
    report['resources'] = dict(workers=workers, reserved_bytes=required,
                               available_bytes=resources['host_available_bytes'])
    save(output / 'study-results.json', report)
    started = perf_counter()
    arguments = [(str(path), str(output / record['candidate_id'])) for record, path in prepared]
    if workers == 1:
        for (record, _), argument in zip(prepared, arguments):
            record.update(_dispatch_candidate(argument))
            if record['status'] == 'COMPLETED':
                record.pop('reason', None)
            save(output / 'study-results.json', report)
    elif arguments:
        with ProcessPoolExecutor(max_workers=min(workers, len(arguments))) as pool:
            pending = {pool.submit(_dispatch_candidate, argument): record
                       for (record, _), argument in zip(prepared, arguments)}
            for future in as_completed(pending):
                record = pending[future]
                try:
                    record.update(future.result())
                except Exception as error:
                    record.update(status='FAILED', reason=type(error).__name__ + ': ' + str(error))
                if record['status'] == 'COMPLETED':
                    record.pop('reason', None)
                save(output / 'study-results.json', report)
    report['elapsed_seconds'] = perf_counter() - started
    save(output / 'study-results.json', report)
    return report


def search_evidence(results, *, search_id, scope, return_definition, cost_definition,
                    window_id, source_receipts, window_role='HISTORICAL_REUSE'):
    """Convert the complete attempted family to P19's authoritative ledger."""
    from factorlab.evaluation.overfitting import SearchEvidence
    records = tuple({key: record[key] for key in
                     ('candidate_id', 'selectable', 'status', 'reason') if key in record}
                    for record in results['candidates'])
    return SearchEvidence(search_id=search_id, scope=scope, return_definition=return_definition,
                          cost_definition=cost_definition, window_id=window_id,
                          window_role=window_role, candidates=records,
                          source_receipts=source_receipts)


def save_search_evidence(path, evidence):
    """Persist an existing SearchEvidence without dropping unavailable attempts."""
    save(path, asdict(evidence))


def measure_study(plan, output, workers):
    """Run an installed study subprocess and measure simultaneous tree RSS."""
    import subprocess
    import sys
    from factorlab.experiments.research_resources import supervise_process_tree

    plan, output = Path(plan).resolve(), Path(output)
    output.mkdir(parents=True, exist_ok=False)
    frozen = json.loads(plan.read_text(encoding='utf-8'))
    command = [sys.executable, '-u', '-I', '-m', __name__,
               '--plan', str(plan), '--output', str((output / 'run').resolve()),
               '--workers', str(workers)]
    with (output / 'run.log').open('w', encoding='utf-8') as log:
        child = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT)
        exit_code, resources = supervise_process_tree(
            child.pid, child.wait, interval_seconds=.25)
    measured = resources.measured
    result = dict(schema_version=1, scope='CALLER_DECLARED_STUDY',
                  candidates=[r['candidate_id'] for r in frozen['candidates']],
                  commit=frozen['commit'], runtime=frozen['component_runtime_sha256'],
                  workers=workers, wall_seconds=measured['wall_seconds'],
                  simultaneous_process_tree_peak_rss_bytes=measured['rss_peak_bytes'],
                  sample_interval_seconds=.25, samples=measured['rss_samples'],
                  exit_code=exit_code)
    save(output / 'measurement.json', result)
    if exit_code:
        raise SystemExit(exit_code)
    return result


def main():
    """Execute a prepared caller-declared study in the installed runtime."""
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plan', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--workers', type=int, required=True)
    args = parser.parse_args()
    print(json.dumps(run_study(args.plan, args.output, workers=args.workers), indent=2))


if __name__ == '__main__':
    main()
