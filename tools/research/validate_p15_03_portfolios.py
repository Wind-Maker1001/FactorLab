"""Compare registered retained account evidence across explicit source trees."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import time


CASES = {
    'base': ('batch-input-base-v2', 'account-batch-base-v2'),
    'double_cost': ('batch-input-double', 'account-batch-double'),
    'execution_stress': ('batch-input-stress', 'account-batch-stress'),
}


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False), encoding='utf-8')


def equal(actual, expected, label):
    if actual != expected:
        raise AssertionError(f'{label} differs')


def compare_file(actual, expected):
    import pandas as pd

    if actual.suffix == '.json':
        equal(read_json(actual), read_json(expected), str(actual))
    elif actual.suffix == '.csv':
        pd.testing.assert_frame_equal(pd.read_csv(actual), pd.read_csv(expected), check_exact=True)
    elif actual.suffix == '.parquet':
        pd.testing.assert_frame_equal(pd.read_parquet(actual), pd.read_parquet(expected), check_exact=True)
    else:
        raise ValueError(f'unrecognized capture artifact: {actual.name}')


def worker(args):
    # Each invocation imports only one explicitly selected source tree.
    sys.path.insert(0, str(args.source.resolve()/'src'))
    if args.worker == 'targets':
        import pandas as pd
        from factorlab.research.cross_sectional_data import load_public_panel

        contract = read_json(args.study/'contract.json')
        workflow = args.source/'src/factorlab/research/alpha_workflow.py'
        driver = workflow if workflow.is_file() else args.source/'tools/research/run_alpha_discovery.py'
        spec = importlib.util.spec_from_file_location('retained_alpha_driver', driver)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        panel = load_public_panel(Path(contract['data_root']))
        config = dict(contract['config'])
        config['data_range'] = [config['windows']['research'][0], config['data']['end']]
        _, targets, _, _ = module.make_targets(panel, config)
        args.output.mkdir(parents=True, exist_ok=False)
        for name, target in targets.items():
            pd.testing.assert_frame_equal(target, pd.read_parquet(args.study/'targets'/(name+'.parquet')),
                                          check_exact=True)
            target.to_parquet(args.output/(name+'.parquet'))
        write_json(args.output/'result.json', dict(targets=sorted(targets), retained_targets_exact=True))
        return

    from factorlab.research.cross_sectional_registered import run_registered

    definition = read_json(args.definition)
    started = time.perf_counter()
    report = run_registered(args.definition, args.definition.with_suffix('.npz'), args.output,
                            device='cpu', commit=definition['code_commit'], workers=1,
                            output_level=args.level)
    write_json(args.output/'validation-timing.json', dict(seconds=time.perf_counter()-started))
    print(json.dumps(dict(account=args.definition.stem, level=args.level,
                          paths=len(report['paths']))), flush=True)


def invoke(args, output, source, *, definition=None, level=None, study=None):
    command = [sys.executable, '-I', str(Path(__file__).resolve()), '--worker',
               'targets' if study else 'replay', '--source', str(source.resolve()),
               '--output', str(output.resolve())]
    if study:
        command.extend(['--study', str(study.resolve())])
    else:
        command.extend(['--definition', str(definition.resolve()), '--level', level])
    subprocess.run(command, check=True, cwd=args.output.resolve())


def complete_capture(root, ordinal):
    return root/'captures'/f'path-{ordinal}'


def compare_full(actual, expected):
    names = {path.name for path in actual.iterdir()}
    equal(names, {path.name for path in expected.iterdir()}, 'Full capture artifact set')
    for name in sorted(names):
        compare_file(actual/name, expected/name)


def compare_standard(standard, full):
    import pandas as pd

    for name in ('daily.csv', 'fills.csv', 'orders.json', 'attribution.json'):
        compare_file(standard/name, full/name)
    equal(read_json(standard/'summary.json'), read_json(full/'research-summary.json'),
          'Standard research summary')
    left, right = read_json(standard/'terminal.json'), read_json(full/'terminal.json')
    # Existing writers serialize datetimes with different separators.
    for key in ('timestamp', 'default_timestamp'):
        if left[key] is not None:
            left[key] = pd.Timestamp(left[key]).isoformat()
        if right[key] is not None:
            right[key] = pd.Timestamp(right[key]).isoformat()
    equal(left, right, 'Standard terminal account')


def validate_account(args, job):
    case, frozen, definition = job
    root = args.output/case/definition.stem
    baseline = root/'baseline-full'
    invoke(args, baseline, args.baseline_source, definition=definition, level='full')
    current = {}
    for level in ('summary', 'standard', 'full'):
        current[level] = root/('current-'+level)
        invoke(args, current[level], args.source, definition=definition, level=level)
    old_report = read_json(baseline/'cross-sectional-replays.json')
    reports = {level: read_json(path/'cross-sectional-replays.json')
               for level, path in current.items()}
    equal([p['id'] for p in reports['full']['paths']],
          [p['id'] for p in old_report['paths']], 'registered path order')
    for ordinal, old in enumerate(old_report['paths']):
        full = complete_capture(current['full'], ordinal)
        compare_full(full, complete_capture(baseline, ordinal))
        for level, report in reports.items():
            path = report['paths'][ordinal]
            equal(path['id'], old['id'], 'registered path identity')
            for key in ('summary', 'research_summary', 'identity'):
                equal(path[key], old[key], f'{case}/{definition.stem}/{level}/{key}')
            equal(path['output_policy']['complete_audit'], level == 'full',
                  f'{level} complete-audit policy')
        compare_standard(complete_capture(current['standard'], ordinal), full)
        frozen_capture = args.inputs/frozen/definition.stem/'captures'/str(ordinal)
        for name in ('summary.json', 'terminal.json', 'attribution.json', 'audit.json',
                     'daily.csv', 'fills.csv', 'targets.parquet'):
            compare_file(full/name, frozen_capture/name)
        # Frozen captures predate some newer artifacts; compare every shared artifact
        # except the explicitly versioned output-policy receipt.
        for name in ('snapshots.parquet', 'orders.json', 'execution-constraints.json'):
            if (frozen_capture/name).exists():
                compare_file(full/name, frozen_capture/name)
    result = dict(case=case, account=definition.stem, paths=len(old_report['paths']),
                  baseline_full_exact=True, retained_full_exact=True,
                  current_output_levels_exact=True)
    return result


def validate(args):
    import pandas as pd

    args.output.mkdir(parents=True, exist_ok=False)
    started = time.perf_counter()
    results = []
    jobs = []
    for case in args.cases:
        bundle, frozen = CASES[case]
        definitions = [p.with_suffix('.json') for p in sorted((args.inputs/bundle).glob('*.npz'))]
        if args.accounts:
            definitions = [p for p in definitions if p.stem in args.accounts]
            equal({p.stem for p in definitions}, set(args.accounts), f'{case} selected accounts')
        if not definitions:
            raise ValueError(f'no registered bundles for {case}')
        for definition in definitions:
            jobs.append((case, frozen, definition))
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for result in pool.map(lambda job: validate_account(args, job), jobs):
            results.append(result)
            write_json(args.output/'results.json', dict(status='RUNNING', accounts=results))
            print(json.dumps(result), flush=True)
    reconstruction = None
    if args.study:
        for name, source in [('baseline-targets', args.baseline_source), ('current-targets', args.source)]:
            invoke(args, args.output/name, source, study=args.study)
        reconstruction = read_json(args.output/'current-targets/result.json')
        equal(reconstruction, read_json(args.output/'baseline-targets/result.json'), 'target registry')
        for name in reconstruction['targets']:
            pd.testing.assert_frame_equal(pd.read_parquet(args.output/'current-targets'/(name+'.parquet')),
                pd.read_parquet(args.output/'baseline-targets'/(name+'.parquet')), check_exact=True)
        reconstruction['baseline_targets_exact'] = True
    write_json(args.output/'results.json', dict(status='PASS', accounts=results,
               target_reconstruction=reconstruction, seconds=time.perf_counter()-started))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--baseline-source', type=Path)
    parser.add_argument('--inputs', type=Path,
                        help='Retained root containing batch-input-* and account-batch-* directories')
    parser.add_argument('--output', type=Path, required=True, help='New private evidence directory')
    parser.add_argument('--cases', nargs='+', choices=CASES, default=list(CASES))
    parser.add_argument('--workers', type=int, choices=range(1, 17), default=1,
                        help='Concurrent isolated account jobs (default: 1)')
    parser.add_argument('--accounts', nargs='+', help='Optional exact account stems for a smaller run')
    parser.add_argument('--study', type=Path,
                        help='Optional retained study root: rebuild and compare every saved target')
    parser.add_argument('--worker', choices=('replay', 'targets'), help=argparse.SUPPRESS)
    parser.add_argument('--definition', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--level', choices=('summary', 'standard', 'full'), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker:
        worker(args)
    else:
        if args.baseline_source is None or args.inputs is None:
            parser.error('--baseline-source and --inputs are required')
        validate(args)


if __name__ == '__main__':
    main()
