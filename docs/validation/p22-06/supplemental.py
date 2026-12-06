"""Additional installed-CLI measurements using explicit retained inputs."""
import argparse
import copy
import json
from pathlib import Path
import shutil

from acceptance import invoke, save


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--python', required=True, type=Path)
    parser.add_argument('--controlled-inputs', required=True, type=Path)
    parser.add_argument('--work', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--version-store', required=True, type=Path)
    parser.add_argument('--version', required=True)
    parser.add_argument('--requirements', required=True, type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    args.output = args.output.resolve()
    shutil.copytree(args.controlled_inputs, args.work / 'inputs')
    manifest_path = (args.work / 'inputs' / 'manifest.json').resolve()
    manifest = json.loads(manifest_path.read_text())
    second = copy.deepcopy(manifest['tasks'][0])
    second['id'] = 'controlled-replication'
    manifest['tasks'].append(second)
    manifest_path.write_text(json.dumps(manifest))
    run = (args.work / 'run').resolve()
    invoke(args.python, args.output, 'replicated-local',
           ['local', '--manifest', str(manifest_path), '--output', str(run)])
    report = invoke(args.python, args.output, 'repeated-comparison',
                    ['compare', '--tracker', str(run / 'tracker'), '--run-id',
                     manifest['tasks'][0]['id'], '--run-id', second['id'], '--json'])
    assert not report['comparable']
    assert any(issue['code'] == 'UNKNOWN_FINANCIAL_IDENTITY' for issue in report['issues'])
    invoke(args.python, args.output, 'funding-match',
           ['match', '--version-store', str(args.version_store.resolve()),
            '--data-version', args.version, '--data-type', 'funding', '--limit', '2',
            '--requirements', str(args.requirements.resolve()), '--json'])
    for label, change in [('missing-input', lambda t: t['inputs'].pop('data')),
                          ('invalid-parameter', lambda t: t['parameters'].update(unknown=True))]:
        invalid = copy.deepcopy(manifest)
        change(invalid['tasks'][0])
        path = manifest_path.parent / (label + '.json')
        save(path, invalid)
        report = invoke(args.python, args.output, label,
                        ['validate', '--manifest', str(path), '--json'], expected_exit=2)
        assert not report['valid'] and report['diagnostics']


if __name__ == '__main__':
    main()
