"""Declared incremental checks and a full run that retains and propagates failures."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parent))
ROOT = Path(__file__).resolve().parents[2]
SUITES = {
    'core': [
        'tests/research/test_factors_phase1.py',
        'tests/research/test_factor_metrics_golden.py',
        'tests/research/test_models_phase2.py',
        'tests/research/test_tree_models_phase3.py',
        'tests/research/test_walk_forward_runner_phase2.py',
        'tests/research/test_prediction_metrics_phase2.py',
        'tests/research/test_exploratory_statistical_audit.py',
        'tests/research/test_portfolio_backtest_phase2.py',
        'tests/research/test_execution_backtest_phase3.py',
    ],
    'cross-market': ['tests/cross_market'],
    'financial-gates': [
        'tests/security',
        'tests/research/test_qualification_admission_boundaries.py',
        'tests/research/test_forward_activation_phase4.py',
        'tests/research/test_forward_policy_phase4.py',
        'tests/cross_market/test_exploratory_scenario.py',
    ],
    'current': [],  # Exhaustive nonhistorical selection, with an exact inventory.
    'configuration': [
        'tests/research/test_config_roots.py', 'tests/research/test_config.py',
        'tests/research/test_local_cli_pipeline.py::test_relative_import_paths_use_repository_root_from_another_cwd',
        'tests/research/test_real_factor_label_smoke.py::test_main_from_other_cwd_resolves_repo_relative_config',
    ],
    'locking': ['tests/research/test_forward_full_predictions.py',
                'tests/research/test_forward_signal_recorder_phase4.py',
                'tests/research/test_signal_lock_native.py'],
    'historical': [],  # Only the immutable 186-record historical partition.
    'legacy': [],  # All configured tests, with no selection or deselection override.
}


def validation_inputs():
    paths = subprocess.check_output(
        ['git', 'ls-files', '--cached', '--others', '--exclude-standard', '-z'], cwd=ROOT).split(b'\0')
    return {p.decode('utf-8'): hashlib.sha256((ROOT/p.decode('utf-8')).read_bytes()).hexdigest()
            for p in paths if p and (ROOT/p.decode('utf-8')).is_file()}


def summary(path):
    if not path.exists():
        return {'status': 'NOT_OBSERVED'}
    cases = list(ET.parse(path).getroot().iter('testcase'))
    counts = dict(tests=len(cases), passed=0, failures=0, errors=0, skipped=0)
    for case in cases:
        outcome = ('errors' if case.find('error') is not None else
                   'failures' if case.find('failure') is not None else
                   'skipped' if case.find('skipped') is not None else 'passed')
        counts[outcome] += 1
    return counts


def run(suite, output, shard=None, risk_plan=None, shard_count=3, shard_plan=None, workers=0,
        split_modules=(), dependencies=None, validation_before=None):
    output.mkdir(parents=True, exist_ok=False)
    before = validation_inputs() if validation_before is None else validation_before
    head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    if suite == 'targeted':
        from targeted_validation import validate_plan
        targets = validate_plan(ROOT, risk_plan)
        if not targets:
            receipt = dict(schema='FACTORLAB_INCREMENTAL_CI_V1', suite=suite,
                           subject_sha=head, status='PASS', targets=[],
                           counts=dict(tests=0), required_execution_observed=True,
                           reason='trusted plan requires no additional tests')
            (output/'receipt.json').write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
            print('No additional tests required by trusted plan', flush=True)
            return 0
    else:
        targets = SUITES[suite]
    if suite == 'historical':
        with (ROOT/'docs/ci/CI_BASELINE_FAILURE_MATRIX.csv').open(encoding='utf-8-sig', newline='') as stream:
            import csv
            targets = sorted({row['test_id'].split('::')[0] for row in csv.DictReader(stream)})
    command = [sys.executable, '-u', '-m', 'pytest', *targets, '-v' if shard is not None else '-q',
               '--continue-on-collection-errors', '--basetemp='+str(output/'tmp'),
               '-o', 'cache_dir='+str(output/'pytest-cache'),
               '--junitxml='+str(output/'tests.xml')]
    if suite == 'targeted':
        target_file = output/'targets.json'
        target_file.write_text(json.dumps(targets) + '\n', encoding='utf-8')
        command = [sys.executable, '-I', '-u', str(Path(__file__).with_name('targeted_validation.py')),
                   '--execution-inventory='+str(output/'execution.json'),
                   '--targets-json='+str(target_file), *command[4 + len(targets):]]
    if shard_plan is not None:
        command = [sys.executable, '-I', '-u', str(Path(__file__).with_name('current_execution.py')),
                   *command[4:], '--trusted-shard-plan='+str(shard_plan)]
    if suite in ('current', 'historical'):
        if shard_plan is None:
            command += ['-p', 'tools.ci.current_validation']
        command += [
                    '--current-layer-inventory='+str(output/'selection.json'),
                    '--execution-inventory='+str(output/'execution.json')]
    if suite == 'historical':
        command += ['--historical-only']
    if shard is not None:
        command += ['--current-shard='+str(shard), '--current-shard-count='+str(shard_count), '--durations=30']
    if workers:
        command += ['-n', str(workers), '--dist=loadscope', '--max-worker-restart=0']
        command += ['--current-split-module=' + module for module in split_modules]
    env = dict(os.environ, MPLBACKEND='Agg', PYTHONUTF8='1', PYTHONHASHSEED='0', TZ='UTC',
               OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1', MKL_NUM_THREADS='1',
               NUMEXPR_NUM_THREADS='1', NUMEXPR_MAX_THREADS='1', VECLIB_MAXIMUM_THREADS='1',
               BLIS_NUM_THREADS='1')
    env.pop('PYTHONPATH', None)
    if dependencies is None:
        dependencies = subprocess.check_output([sys.executable, '-m', 'pip', 'freeze', '--all'], text=True)
    (output/'dependencies.txt').write_text(dependencies, encoding='utf-8')
    started = time.perf_counter()
    print('Running:', subprocess.list2cmdline(command), flush=True)
    with (output/'tests.log').open('wb') as log:
        with subprocess.Popen(command, cwd=ROOT, env=env, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT) as process:
            for line in process.stdout:
                log.write(line)
                log.flush()
                sys.stdout.buffer.write(line)
                sys.stdout.buffer.flush()
            code = process.wait()
    after = validation_inputs()
    unchanged = before == after
    observed = True
    execution = None
    evidence_error = None
    if suite == 'targeted':
        from targeted_validation import execution_passed
        try:
            execution = json.loads((output/'execution.json').read_text(encoding='utf-8'))
            observed = execution_passed(execution, targets, actual_exit_code=code)
        except (OSError, UnicodeError, ValueError, KeyError, TypeError, AttributeError) as error:
            observed = False
            execution = None
            evidence_error = dict(type=type(error).__name__, message=str(error))
    if suite == 'current':
        from collections import Counter
        execution = json.loads((output/'execution.json').read_bytes())
        inventory = json.loads((output/'selection.json').read_bytes())
        expected = inventory['selected']
        observed = (code == execution['exit_code'] == 0
                    and not execution['collection_errors'] and not execution['report_errors']
                    and Counter(execution['started']) == Counter(expected)
                    and Counter(execution['completed']) == Counter(expected)
                    and set(execution['reports']) == set(expected)
                    and all(phases == dict(setup='passed', call='passed', teardown='passed')
                            for phases in execution['reports'].values()))
    receipt = dict(schema='FACTORLAB_INCREMENTAL_CI_V1', suite=suite, shard=shard, shard_count=shard_count,
                   workers=workers,
                   scope='FULL_PROJECT_REGRESSION' if suite == 'legacy' else 'DECLARED_INCREMENTAL_SCOPE',
                   status='PASS' if (code == 0 or suite == 'targeted') and unchanged and observed else 'FAIL',
                   exit_code=code, subject_sha=head,
                   github_event_sha=os.environ.get('GITHUB_SHA'),
                   github_pr_head_sha=os.environ.get('FACTORLAB_PR_HEAD_SHA'),
                   trusted_base_sha=os.environ.get('FACTORLAB_TRUSTED_BASE_SHA'),
                   github_run_id=os.environ.get('GITHUB_RUN_ID'),
                   github_run_attempt=os.environ.get('GITHUB_RUN_ATTEMPT'),
                   python=sys.version, platform=platform.platform(), command=command,
                   dependencies_sha256=hashlib.sha256(dependencies.encode()).hexdigest(),
                   environment={k: env[k] for k in ('MPLBACKEND', 'PYTHONUTF8', 'PYTHONHASHSEED', 'TZ',
                       'OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS',
                       'NUMEXPR_NUM_THREADS', 'NUMEXPR_MAX_THREADS',
                       'VECLIB_MAXIMUM_THREADS', 'BLIS_NUM_THREADS')},
                   targets=targets, counts=summary(output/'tests.xml'),
                   validation_inputs_unchanged=unchanged, validation_input_sha256=after,
                   required_execution_observed=observed,
                   elapsed_seconds=time.perf_counter()-started,
                   financial_authorization='BLOCKED', formal_admission='FORMAL_ADMISSION_BLOCKED',
                   pit='PIT_UNVERIFIED', hfq='HFQ_UNVERIFIED', no_live_money=True)
    if suite == 'targeted':
        receipt.update(execution_evidence_status='UNAVAILABLE' if evidence_error else
                       ('VERIFIED' if observed else 'REJECTED'),
                       execution_evidence_error=evidence_error)
        if observed:
            receipt.update(execution_platform=execution['platform'],
                           platform_inapplicable=execution['platform_excluded'],
                           historical_status=execution['historical_status'],
                           historical_blocked=execution['historical_collected']
                           + execution['historical_collection_errors'],
                           historical_matrix_sha256=execution['historical_matrix_sha256'])
        else:
            receipt.update(historical_status='NOT_VERIFIED', historical_blocked=None,
                           historical_matrix_sha256=None)
    if shard_plan is not None:
        from pr_identity import sharding
        spec = risk_plan['sharding']
        inventory = json.loads((output/'selection.json').read_bytes())
        receipt['sharding'] = sharding.binding(spec, f'{sys.version_info.major}.{sys.version_info.minor}',
                                      inventory['current'])
    (output/'receipt.json').write_text(json.dumps(receipt, indent=2)+'\n', encoding='utf-8')
    print(suite, receipt['status'], json.dumps(receipt['counts']), 'exit', code, flush=True)
    if suite == 'targeted':
        return int(not unchanged or not observed)
    return code if code else int(not unchanged or not observed)


def main():
    global ROOT
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repository', type=Path)
    parser.add_argument('--risk-plan', type=Path)
    parser.add_argument('--identity', type=Path)
    parser.add_argument('--suite', choices=[*SUITES, 'incremental', 'targeted'], required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--shard', type=int, choices=range(4))
    parser.add_argument('--shard-count', type=int, choices=(3, 4), default=3)
    parser.add_argument('--workers', type=int, choices=(0, 2, 4), default=0)
    parser.add_argument('--split-module', action='append', default=[])
    args = parser.parse_args()
    if args.split_module and not args.workers:
        parser.error('--split-module requires --workers')
    if args.workers and args.suite != 'current':
        parser.error('--workers currently requires --suite current')
    if args.shard is not None and args.shard >= args.shard_count:
        parser.error('--shard must be less than --shard-count')
    if args.shard is not None and args.suite != 'current':
        parser.error('--shard requires --suite current')
    if args.suite == 'targeted' and (args.repository is None or args.risk_plan is None):
        parser.error('--suite targeted requires --repository and --risk-plan')
    if args.risk_plan is not None and args.suite not in ('targeted', 'current'):
        parser.error('--risk-plan requires --suite targeted or current')
    if args.suite == 'current' and args.risk_plan is not None and (
            args.repository is None or args.identity is None or args.shard is None):
        parser.error('trusted current execution requires --repository, --identity and --shard')
    if args.repository is not None:
        ROOT = args.repository.resolve()
    shard_plan = None
    risk_plan = json.loads(args.risk_plan.read_text(encoding='utf-8')) if args.risk_plan else None
    if args.suite == 'current' and args.risk_plan is not None:
        import pr_identity
        expected = pr_identity.event_identity(
            json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_bytes()), os.environ)
        risk_plan = pr_identity.validate(ROOT, expected, json.loads(args.identity.read_bytes()),
                             args.risk_plan.read_bytes(), os.environ['VALIDATION_SUBJECT'],
                             os.environ['RISK_SHA256'], shard_count=args.shard_count)
        shard_plan = args.risk_plan.resolve()
    output = args.output.resolve()
    selected = ['core', 'cross-market', 'financial-gates'] if args.suite == 'incremental' else [args.suite]
    dependencies = subprocess.check_output([sys.executable, '-m', 'pip', 'freeze', '--all'], text=True)
    validation_before = validation_inputs()
    codes = [run(suite, output/suite, args.shard, risk_plan, args.shard_count, shard_plan, args.workers,
                 args.split_module, dependencies, validation_before)
             for suite in selected]
    return max(codes)


if __name__ == '__main__':
    raise SystemExit(main())
