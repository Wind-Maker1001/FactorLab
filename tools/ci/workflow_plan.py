"""Adapt trusted impact selection to the PR workflow's executable job requirements."""
import argparse
import fnmatch
import json
import os
from pathlib import Path, PurePosixPath


CAPABILITIES = {
    'cloud-software': 'cloud_software',
    'cloud-systemd': 'cloud_systemd',
    'cloud-lightweight': 'cloud_lightweight',
    'cloud-resources': 'cloud_resources',
    'cloud-recovery': 'cloud_recovery',
    'arm64-recovery': 'recovery',
    'grid-economics': 'grid',
}
# TODO(CI-02): Remove the V2 path-filter adapter after precise capabilities land.
# These are the retired automatic workflow filters, not a second impact selector.
LEGACY_FILTERS = {
    'cloud': (
        'src/factorlab/integrations/binance_futures_trading/**',
        'src/factorlab/integrations/alpaca/**',
        'src/factorlab/integrations/disaster_recovery.py',
        'tests/integrations/test_periodic_snapshot.py',
        'tests/integrations/test_alpaca_backup_evidence.py',
        'tools/evidence/alpaca_backup.py',
        'tests/integrations/test_runtime_migration.py',
        'tests/integrations/test_p10_13_capacity.py', 'tests/test_runtime_capacity.py',
        'tests/integrations/acceptance_runtime_capacity_linux.py',
        'requirements/execution-dual-linux-py313.lock.txt',
        'tests/integrations/test_demo_cloud*',
        'tools/evidence/backup_runtime.py', 'tools/evidence/runtime_capacity.py',
        'tools/install_alpaca_paper_runtime.sh', 'tools/install_demo_strategy_runtime.py',
        'tests/integrations/test_demo_execute_systemd.py',
        'tests/integrations/test_strategy_deployment_s03.py',
        'tests/integrations/test_unified_cloud_strategy_s04.py',
        'src/factorlab/strategies/**', 'deploy/systemd/**',
        'tools/ci/demo_cloud_systemd.py', 'tools/ci/demo_execute_systemd.py',
        'tools/ci/binance_mailbox_acceptance.py',
        'requirements/execution-binance.txt', 'requirements/execution-tradfi.txt',
        'src/factorlab/time_utils.py', 'src/factorlab/experiments/__init__.py',
        'src/factorlab/experiments/grid_funding_adaptive.py',
        '.github/workflows/demo-cloud-runtime.yml',
    ),
    'recovery': (
        '.github/workflows/disaster-recovery.yml', 'deploy/systemd/**',
        'src/factorlab/integrations/**',
        'tests/integrations/test_*disaster_recovery.py',
        'tests/integrations/test_offsite_backup.py',
        'tools/ci/disaster_recovery_portability.py',
    ),
    'grid': (
        'src/factorlab/research/grid_simulation/**', 'src/factorlab/strategies/**',
        'src/factorlab/trading/**', 'src/factorlab/experiments/grid_funding_adaptive.py',
        'tests/research/test_grid_batch_*.py', '.github/workflows/grid-economics.yml',
    ),
}


def inert_document(path):
    return (path in {'README.md', 'LICENSE', 'NOTICE', 'CONTRIBUTING.md', 'SECURITY.md'} or
            (path.startswith(('docs/user/', 'docs/validation/')) and
             PurePosixPath(path).suffix in {'.md', '.rst', '.txt', '.json', '.csv', '.xml'}))


def build(plan, *, measurement_only=False):
    if plan['schema'] != 'FACTORLAB_PR_RISK_V2':
        raise ValueError('unsupported impact plan schema')
    for key in ('current', 'locking', 'package', 'review'):
        if type(plan[key]) is not bool:
            raise ValueError('impact flags must be booleans')
    selection = plan.get('selection')
    result = dict(schema='FACTORLAB_WORKFLOW_PLAN_V1')
    if selection is None:
        # Only inert documents with no executable consumer can bypass baseline tests.
        no_software = (not any(plan[key] for key in ('current', 'locking', 'package', 'review'))
                       and not plan['targeted_tests'] and
                       all(inert_document(path) for path in plan['affected']))
        result.update(fast=not no_software, targeted=bool(plan['targeted_tests']))
        for job, patterns in LEGACY_FILTERS.items():
            result[job] = any(fnmatch.fnmatchcase(path, pattern)
                              for path in plan['files'] for pattern in patterns)
        for output in CAPABILITIES.values():
            if output.startswith('cloud_'):
                result[output] = result['cloud']
        result['selection_source'] = 'legacy-v2'
    else:
        scope = selection['scope']
        if scope not in ('none', 'targeted', 'full'):
            raise ValueError('invalid selection scope')
        capabilities = set(selection['capabilities'])
        unknown = capabilities - CAPABILITIES.keys() - {'locking', 'colab-linux-locking', 'distribution'}
        if unknown:
            raise ValueError('unknown execution capabilities: ' + ', '.join(sorted(unknown)))
        if scope == 'full' and not plan['current']:
            raise ValueError('full selection requires current inventory execution')
        if scope == 'none' and (selection['targets'] or selection['matrix'] or capabilities):
            raise ValueError('empty scope contains executable requirements')
        result.update(fast=scope != 'none', targeted=bool(selection['targets']))
        for capability, output in CAPABILITIES.items():
            result[output] = capability in capabilities
        result['cloud'] = any(result[key] for key in CAPABILITIES.values() if key.startswith('cloud_'))
        result['selection_source'] = 'precise'
    if selection is None:
        result['targeted_matrix'] = [dict(python='3.13', os=system, arch='x64', runner=system)
                                     for system in ('windows-latest', 'ubuntu-latest')
                                     if result['targeted']]
    else:
        runners = {('windows-latest', 'x64'): 'windows-latest',
                   ('ubuntu-24.04', 'x64'): 'ubuntu-24.04',
                   ('ubuntu-24.04', 'arm64'): 'ubuntu-24.04-arm'}
        matrix = []
        for row in selection['matrix']:
            if row['scope'] != 'targeted' or not row['targets']:
                continue
            if row['python'] not in ('3.13', '3.14'):
                raise ValueError('unsupported targeted Python')
            environment = row['os'], row['arch']
            if environment not in runners:
                raise ValueError('unsupported targeted runner environment')
            matrix.append(dict(python=row['python'], os=row['os'], arch=row['arch'],
                               runner=runners[environment]))
        if selection['scope'] == 'targeted' and selection['targets'] and not matrix:
            raise ValueError('targeted selection has no matching execution environments')
        result['targeted_matrix'] = matrix
        result['targeted'] = bool(matrix)
    # Full coverage retains the independently verified two-version Windows inventory.
    result.update({key: plan[key] for key in ('current', 'locking', 'package', 'review')})
    if selection is not None and selection['scope'] == 'none' and any(
            result[key] for key in ('current', 'locking', 'package', 'review')):
        raise ValueError('empty selection contradicts mandatory extensions')
    result['tasks'] = [key for key in ('fast', 'targeted', 'current', 'locking', 'package',
                                      'review', 'recovery', 'grid')
                       if result[key] and not (key == 'review' and measurement_only)]
    result['tasks'] += ['cloud-' + key for key in ('software', 'systemd', 'lightweight', 'resources', 'recovery')
                        if result['cloud_' + key]]
    result['execution'] = bool(result['tasks'])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--risk-plan', type=Path, required=True)
    parser.add_argument('--github-output', type=Path, required=True)
    parser.add_argument('--measurement-only', choices=('true', 'false'), default='false')
    args = parser.parse_args()
    measurement = args.measurement_only == 'true'
    if measurement and os.environ['GITHUB_EVENT_NAME'] != 'workflow_dispatch':
        raise ValueError('measurement requires manual dispatch')
    plan = json.loads(args.risk_plan.read_text(encoding='utf-8'))
    plan['workflow'] = build(plan, measurement_only=measurement)
    args.risk_plan.write_text(json.dumps(plan, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    with args.github_output.open('a', encoding='utf-8') as stream:
        for key, value in plan['workflow'].items():
            if type(value) is bool:
                stream.write(f'{key}={str(value).lower()}\n')
            elif key in ('tasks', 'targeted_matrix'):
                stream.write(key + '=' + json.dumps(value, separators=(',', ':')) + '\n')


if __name__ == '__main__':
    main()
