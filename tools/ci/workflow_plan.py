"""Adapt trusted impact selection to the PR workflow's executable job requirements."""
import argparse
import json
import os
from pathlib import Path


CAPABILITIES = {
    'cloud-software': 'cloud_software',
    'cloud-systemd': 'cloud_systemd',
    'cloud-lightweight': 'cloud_lightweight',
    'cloud-resources': 'cloud_resources',
    'cloud-recovery': 'cloud_recovery',
    'arm64-recovery': 'recovery',
    'grid-economics': 'grid',
}
def build(plan, *, measurement_only=False):
    if plan['schema'] != 'FACTORLAB_PR_RISK_V2':
        raise ValueError('unsupported impact plan schema')
    for key in ('current', 'locking', 'package', 'review'):
        if type(plan[key]) is not bool:
            raise ValueError('impact flags must be booleans')
    selection = plan['selection']
    result = dict(schema='FACTORLAB_WORKFLOW_PLAN_V1')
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
    if selection['scope'] == 'none' and any(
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
