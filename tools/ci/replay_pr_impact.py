"""Replay trusted analysis over merge parents without executing candidate code."""
import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import cProfile
import csv
import importlib.util
import io
import json
from pathlib import Path
import platform
import subprocess
import sys
import time


REPLAY_MERGES = ('a08b5b1a', 'f67751d2', '9038a24e', '07bd0a1b',
                 'c16500c9', '0440b9d7', '1a4619df', 'd725a402')
ROUND_ONE_REVISION = 'ec3b4236'
TEST_MODEL = 'tracked test files minus historical collection-blocked files; not parametrized case counts'
JOB_MODEL = 'baseline factorlab-pr.yml model: four fixed jobs, current shards/coverage, locking, package, review; not integrated hosted job counts'


def git(repository, *args):
    return subprocess.check_output(['git', *args], cwd=repository)


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def inventory(repository, revision):
    entries = git(repository, 'ls-tree', '-r', '--name-only', revision).decode().splitlines()
    files = {p for p in entries if p.startswith('tests/') and
             Path(p).name.startswith('test_') and p.endswith('.py')}
    matrix = git(repository, 'show', revision + ':docs/ci/CI_BASELINE_FAILURE_MATRIX.csv').decode('utf-8-sig')
    files -= {row['test_id'] for row in csv.DictReader(io.StringIO(matrix)) if '::' not in row['test_id']}
    return files


def event(case, stage, **values):
    print(json.dumps(dict(case=case, stage=stage, **values)), flush=True)


def measure(analyzer, repository, base, head, case, profile=None):
    cache = analyzer.AnalysisCache()
    timings = []
    original_run = analyzer.subprocess.run
    original_graph = analyzer.graph
    git_seconds = 0.0
    git_calls = 0

    def timed_run(command, *args, **kwargs):
        nonlocal git_seconds, git_calls
        is_git = isinstance(command, (list, tuple)) and command[0] == 'git'
        if is_git:
            event(case, 'git-start', command=command[:2])
        start = time.perf_counter()
        result = original_run(command, *args, **kwargs)
        if is_git:
            elapsed = time.perf_counter() - start
            git_seconds += elapsed
            git_calls += 1
            event(case, 'git-complete', command=command[:2], seconds=elapsed)
        return result

    def timed_graph(*args, **kwargs):
        start = time.perf_counter()
        event(case, 'graph-start', sources=len(args[0]))
        result = original_graph(*args, **kwargs)
        elapsed = time.perf_counter() - start
        timings.append(elapsed)
        event(case, 'graph-complete', seconds=elapsed)
        return result

    analyzer.subprocess.run, analyzer.graph = timed_run, timed_graph
    try:
        event(case, 'cold-start', profiled=profile is not None)
        start = time.perf_counter()
        if profile is not None:
            profiler = cProfile.Profile()
            plan = profiler.runcall(analyzer.select, repository, base, head, cache)
            profiler.dump_stats(str(profile))
        else:
            plan = analyzer.select(repository, base, head, cache)
        cold = time.perf_counter() - start
        cold_git_seconds, cold_git_calls = git_seconds, git_calls
        event(case, 'cold-complete', seconds=cold, git_seconds=cold_git_seconds,
              git_calls=cold_git_calls)
        event(case, 'warm-start')
        start = time.perf_counter()
        repeated = analyzer.select(repository, base, head, cache)
        warm = time.perf_counter() - start
        if repeated != plan:
            raise ValueError('reused analysis differs from cold analysis')
        event(case, 'warm-complete', seconds=warm, identical_plan=True)
        return plan, cold, warm, dict(cold_git_seconds=cold_git_seconds,
                                     cold_git_calls=cold_git_calls, graph_seconds=timings)
    finally:
        analyzer.subprocess.run, analyzer.graph = original_run, original_graph


def summarize(plan, seconds, warm, current_files, shards):
    full = plan['current']
    tests = (set(plan['targeted_tests']) & current_files) | (current_files if full else set())
    jobs = 4 + (2 * shards + 1 if full else 0) + 2 * plan['locking'] + plan['package'] + plan['review']
    return dict(flags={flag: plan[flag] for flag in ('current', 'locking', 'package', 'review')},
                reason_counts={flag: len(reasons) for flag, reasons in plan['reasons'].items()},
                main_workflow_jobs=jobs, current_shards_per_python=shards,
                selected_test_files=len(tests), targeted_test_files=len(plan['targeted_tests']),
                explicit_node_targets=sum('::' in t for t in plan['selection']['targets']),
                analysis_seconds=seconds, reused_analysis_seconds=warm,
                selection=plan['selection'], targeted_tests=plan['targeted_tests'],
                reasons=plan['reasons'], decisions=plan['decisions'])


def identity(repository, merge):
    parents = git(repository, 'rev-list', '--parents', '-n', '1', merge).decode().split()
    if len(parents) != 3:
        raise ValueError('replay requires an original two-parent PR merge')
    return dict(zip(('merge', 'base', 'head'), parents))


def historical_result(record, historical, environment):
    return dict(**record, evidence_origin=dict(
        baseline_revision=historical['baseline_revision'],
        round_one_revision=ROUND_ONE_REVISION, python=historical['python'],
        test_model=historical['test_model'], job_model=historical['job_model'],
        timing_context='reused historical measurement, not a new paired measurement',
        python_matches_current=historical['python'] == environment['python']))


def run_case(repository, record, shards, workers, profile):
    case = record['merge'][:8]
    event(case, 'inventory-start')
    start = time.perf_counter()
    files = inventory(repository, record['head'])
    event(case, 'inventory-complete', seconds=time.perf_counter() - start, files=len(files))
    analyzer = load(Path(__file__).with_name('pr_risk.py'), 'replayed_current_pr_risk')
    plan, cold, warm, stages = measure(analyzer, repository, record['base'], record['head'], case, profile)
    result = dict(record)
    result['after'] = summarize(plan, cold, warm, files, shards)
    result['after'].update(stage_timings=stages, profiled=profile is not None,
                           timing_context=('bounded concurrent accuracy replay; not serial performance comparison'
                                           if workers > 1 else
                                           'single replay worker on shared host; not isolated performance comparison'))
    event(case, 'case-complete', selected_files=result['after']['selected_test_files'],
          modeled_jobs=result['after']['main_workflow_jobs'])
    return result


def save(path, document):
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(document, indent=2) + '\n', encoding='utf-8')
    temporary.replace(path)


def replay(repository, baseline_revision, merges, shards, output, historical_path,
           workers=1, profile_merge=None, profile_path=None):
    historical = json.loads(historical_path.read_text(encoding='utf-8'))
    if historical['baseline_revision'] != baseline_revision or historical['test_model'] != TEST_MODEL:
        raise ValueError('historical baseline or test counting model mismatch')
    if 'three shards per Python' in historical['job_model'] and shards != 3:
        raise ValueError('historical shard model differs')
    environment = dict(python=sys.version, platform=platform.platform(), executable=sys.executable)
    revision = git(repository, 'rev-parse', 'HEAD').decode().strip()
    document = (json.loads(output.read_text(encoding='utf-8')) if output.exists() else
                dict(schema='FACTORLAB_IMPACT_REPLAY_V2', baseline_revision=baseline_revision,
                     python=sys.version, results=[]))
    if document['baseline_revision'] != baseline_revision or document['python'] != sys.version:
        raise ValueError('checkpoint baseline or interpreter mismatch')
    document.update(schema='FACTORLAB_IMPACT_REPLAY_V2', environment=environment,
                    analyzer_revision=revision, round_one_revision=ROUND_ONE_REVISION,
                    historical_evidence=str(historical_path), test_model=TEST_MODEL,
                    job_model=JOB_MODEL, workers=workers)
    completed = {record['merge']: record for record in document['results']}
    pending = []
    for merge in merges:
        ids = identity(repository, merge)
        old = next(record for record in historical['results'] if record['merge'] == ids['merge'])
        if any(old[key] != value for key, value in ids.items()):
            raise ValueError('historical merge-parent identity mismatch')
        first = old['round_one'] if 'round_one' in old else old['after']
        if old['before']['current_shards_per_python'] != shards or first['current_shards_per_python'] != shards:
            raise ValueError('historical shard counting model mismatch')
        record = historical_result(dict(**ids, before=old['before'], round_one=first), historical, environment)
        if ids['merge'] in completed:
            existing = completed[ids['merge']]
            if any(existing[key] != value for key, value in ids.items()):
                raise ValueError('checkpoint merge-parent identity mismatch')
            existing.update(evidence_origin=record['evidence_origin'])
            event(merge, 'resume-completed')
        else:
            pending.append(record)
    save(output, document)

    def persist(result):
        completed[result['merge']] = result
        document['results'] = list(completed.values())
        save(output, document)
        event(result['merge'][:8], 'checkpoint-saved', completed=len(completed))

    if workers == 1:
        for record in pending:
            profile = profile_path if profile_merge and record['merge'].startswith(profile_merge) else None
            persist(run_case(repository, record, shards, workers, profile))
    else:
        if profile_merge:
            raise ValueError('profile requires a single worker')
        with ProcessPoolExecutor(max_workers=workers) as executor:
            futures = [executor.submit(run_case, repository, record, shards, workers, None) for record in pending]
            for future in as_completed(futures):
                persist(future.result())
    return document


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repository', type=Path, required=True)
    parser.add_argument('--baseline-revision', required=True)
    parser.add_argument('--merge', action='append')
    parser.add_argument('--shards', type=int, choices=(3, 4), default=3)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--historical-evidence', type=Path,
                        default=Path(__file__).resolve().parents[2] / 'docs/validation/ci-02/replay.json')
    parser.add_argument('--workers', type=int, choices=(1, 2), default=1)
    parser.add_argument('--profile-merge')
    parser.add_argument('--profile-output', type=Path)
    args = parser.parse_args()
    if bool(args.profile_merge) != bool(args.profile_output):
        parser.error('--profile-merge and --profile-output must be supplied together')
    replay(args.repository.resolve(), args.baseline_revision, args.merge or REPLAY_MERGES,
           args.shards, args.output, args.historical_evidence, args.workers,
           args.profile_merge, args.profile_output)


if __name__ == '__main__':
    main()
