"""Replay trusted analyzer versions over merge parents without executing candidate code."""
import argparse
import csv
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time


REPLAY_MERGES = ('a08b5b1a', 'f67751d2', '9038a24e', '07bd0a1b',
                 'c16500c9', '0440b9d7', '1a4619df', 'd725a402')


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
    # This is a file inventory, not pytest collection or a count of parametrized cases.
    files = {p for p in entries if p.startswith('tests/') and
             Path(p).name.startswith('test_') and p.endswith('.py')}
    matrix = git(repository, 'show', revision + ':docs/ci/CI_BASELINE_FAILURE_MATRIX.csv').decode('utf-8-sig')
    files -= {row['test_id'] for row in csv.DictReader(io.StringIO(matrix)) if '::' not in row['test_id']}
    return files


def measure(analyzer, repository, base, head, reuse=False):
    cache = analyzer.AnalysisCache() if reuse else None
    start = time.perf_counter()
    plan = analyzer.select(repository, base, head, cache) if reuse else analyzer.select(repository, base, head)
    elapsed = time.perf_counter() - start
    warm = None
    if reuse:
        start = time.perf_counter()
        repeated = analyzer.select(repository, base, head, cache)
        warm = time.perf_counter() - start
        if repeated != plan:
            raise ValueError('reused analysis differs from cold analysis')
    return plan, elapsed, warm


def summarize(plan, seconds, warm, current_files, shards):
    full = plan['current']
    tests = (set(plan['targeted_tests']) & current_files) | (current_files if full else set())
    # Existing factorlab-pr.yml jobs only, with the explicit default shard count.
    jobs = 4 + (2 * shards + 1 if full else 0) + 2 * plan['locking'] + plan['package'] + plan['review']
    result = dict(flags={flag: plan[flag] for flag in ('current', 'locking', 'package', 'review')},
                  reason_counts={flag: len(reasons) for flag, reasons in plan['reasons'].items()},
                  main_workflow_jobs=jobs, current_shards_per_python=shards,
                  selected_test_files=len(tests), targeted_test_files=len(plan['targeted_tests']),
                  explicit_node_targets=sum('::' in target for target in
                                            plan.get('selection', {}).get('targets', ())),
                  analysis_seconds=seconds, reused_analysis_seconds=warm)
    if 'selection' in plan:
        result.update(selection=plan['selection'], targeted_tests=plan['targeted_tests'],
                      reasons=plan['reasons'], decisions=plan['decisions'])
    return result


def replay(repository, baseline_revision, merges, shards):
    candidate = load(Path(__file__).with_name('pr_risk.py'), 'replayed_current_pr_risk')
    results = []
    with tempfile.TemporaryDirectory(prefix='factorlab-risk-baseline-') as temporary:
        source = Path(temporary) / 'baseline_pr_risk.py'
        source.write_bytes(git(repository, 'show', baseline_revision + ':tools/ci/pr_risk.py'))
        baseline = load(source, 'replayed_baseline_pr_risk')
        first_source = Path(temporary) / 'round_one_pr_risk.py'
        first_source.write_bytes(git(repository, 'show', 'ec3b4236:tools/ci/pr_risk.py'))
        (Path(temporary) / 'platform_contract.py').write_bytes(
            git(repository, 'show', 'ec3b4236:tools/ci/platform_contract.py'))
        sys.path.insert(0, temporary)
        try:
            round_one = load(first_source, 'replayed_round_one_pr_risk')
        finally:
            sys.path.remove(temporary)
        for merge in merges:
            parents = git(repository, 'rev-list', '--parents', '-n', '1', merge).decode().split()
            if len(parents) != 3:
                raise ValueError('replay requires an original two-parent PR merge')
            revision, base, head = parents
            current_files = inventory(repository, head)
            old, old_seconds, _ = measure(baseline, repository, base, head)
            first, first_seconds, first_warm = measure(round_one, repository, base, head, reuse=True)
            new, new_seconds, warm = measure(candidate, repository, base, head, reuse=True)
            old_files = (set(old['targeted_tests']) & current_files) | (current_files if old['current'] else set())
            new_files = (set(new['targeted_tests']) & current_files) | (current_files if new['current'] else set())
            result = dict(merge=revision, base=base, head=head,
                          before=summarize(old, old_seconds, None, current_files, shards),
                          round_one=summarize(first, first_seconds, first_warm, current_files, shards),
                          after=summarize(new, new_seconds, warm, current_files, shards),
                          removed_test_files=sorted(old_files - new_files),
                          added_test_files=sorted(new_files - old_files))
            results.append(result)
            print(merge, result['before']['main_workflow_jobs'], '->',
                  result['after']['main_workflow_jobs'], 'jobs;', len(old_files), '->',
                  len(new_files), 'test files;', round(old_seconds, 3), '->',
                  round(new_seconds, 3), 'seconds', flush=True)
    return dict(schema='FACTORLAB_IMPACT_REPLAY_V1', baseline_revision=baseline_revision,
                python=sys.version, job_model='factorlab-pr.yml only; risk, fast, targeted, merge-gate always present',
                test_model='tracked test files minus historical collection-blocked files; not parametrized case counts',
                results=results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repository', type=Path, required=True)
    parser.add_argument('--baseline-revision', required=True)
    parser.add_argument('--merge', action='append')
    parser.add_argument('--shards', type=int, choices=(3, 4), default=3)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = replay(args.repository, args.baseline_revision, args.merge or REPLAY_MERGES, args.shards)
    args.output.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
