"""Installed Runner/Tracker positive comparison; never edits existing records."""
import argparse
import copy
import json
from pathlib import Path

from acceptance import controlled_manifest, invoke, save


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--python', required=True, type=Path)
    parser.add_argument('--commit', required=True)
    parser.add_argument('--work', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--legacy-tracker', required=True, type=Path)
    parser.add_argument('--legacy-run', action='append', required=True)
    args = parser.parse_args()
    args.work.mkdir(parents=True, exist_ok=False)
    args.output.mkdir(parents=True, exist_ok=False)
    args.output = args.output.resolve()
    manifest_path = controlled_manifest(args.work.resolve(), args.commit)
    definition_path = manifest_path.parent / 'definition.json'
    definition = json.loads(definition_path.read_text())
    definition['protocol'].update(initial_capital=10000., investment=.95,
        transfer_cost_bps=5., periods_per_year=252, max_weight=1., mean_block_length=20., cvar_beta=.95)
    definition_path.write_text(json.dumps(definition, indent=2))
    manifest = json.loads(manifest_path.read_text())
    second = copy.deepcopy(manifest['tasks'][0])
    second['id'] = 'controlled-replication'
    manifest['tasks'].append(second)
    manifest_path.write_text(json.dumps(manifest, indent=2))
    run = (args.work / 'run').resolve()
    invoke(args.python, args.output, 'local', ['local', '--manifest', str(manifest_path), '--output', str(run)])
    identifiers = [task['id'] for task in manifest['tasks']]
    command = ['compare', '--tracker', str(run / 'tracker'), '--json']
    for identifier in identifiers:
        command += ['--run-id', identifier]
    comparison = invoke(args.python, args.output, 'positive-comparison', command)
    assert comparison['comparable'] and not comparison['issues']
    checks = []
    for identifier, row in zip(identifiers, comparison['rows']):
        assert row['run_id'] == identifier and row['qualification'] == 'SYNTHETIC'
        study = json.loads((run / identifier / 'study.json').read_text())
        expected = {method + '/' + name: value
                    for method, metrics in study['inference']['comparisons'].items()
                    for name, value in metrics.items() if type(value) in (int, float)}
        assert expected and row['portfolio_metrics'] == expected
        raw = json.loads((run / 'tracker' / 'runs' / (identifier + '.json')).read_text())['payload']['run']
        assert raw['portfolio_metrics'] == expected
        assert raw['validation']['evaluation']['protocol'] == study['protocol']
        assert raw['validation']['evaluation']['qualification'] == 'CONDITIONAL_SYNTHETIC'
        checks.append(dict(run_id=identifier, metric_count=len(expected), metrics_equal_original=True,
                           qualification=row['qualification']))
    legacy = ['compare', '--tracker', str(args.legacy_tracker.resolve()), '--json']
    for identifier in args.legacy_run:
        legacy += ['--run-id', identifier]
    refused = invoke(args.python, args.output, 'legacy-refusal', legacy)
    assert not refused['comparable']
    assert any(issue['code'] == 'UNKNOWN_FINANCIAL_IDENTITY' for issue in refused['issues'])
    save(args.output / 'verification.json', dict(commit=args.commit, checks=checks,
        comparable=True, legacy_comparable=False, qualification='CONDITIONAL_SYNTHETIC'))


if __name__ == '__main__':
    main()
