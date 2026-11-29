"""Consolidate persisted per-path financial audits without counting aliases as executions."""
import argparse
import json
from pathlib import Path


def run(args):
    roots = dict(selected_adverse=args.selected_adverse, dynamic=args.dynamic, bh=args.bh,
        dynamic_adverse=args.dynamic_adverse, bh_adverse=args.bh_adverse,
        mechanisms=args.mechanisms, ablations=args.ablations, gross_controls=args.gross_controls)
    groups = []
    selected = json.loads((args.selected/'paths.json').read_text())
    groups.append(dict(group='selected_three_cases', audited_paths=len(selected),
        failed_paths=sum(not row['passed'] for row in selected)))
    for name, root in roots.items():
        paths = sorted(root.glob('fold-*/*/*/audit.json'))
        reports = [json.loads(path.read_text()) for path in paths]
        groups.append(dict(group=name, audited_paths=len(reports),
            failed_paths=sum(not row['passed'] for row in reports)))
    expected = dict(selected_three_cases=120, selected_adverse=40, dynamic=180, bh=60,
        dynamic_adverse=60, bh_adverse=20, ablations=200, gross_controls=80)
    for group in groups:
        if group['group'] in expected and group['audited_paths'] != expected[group['group']]:
            raise ValueError(f'incomplete audit group: {group}')
        if group['failed_paths']:
            raise ValueError(f'failed financial audit group: {group}')
    records = json.loads((args.mechanisms/'paths.json').read_text())
    selected_keys = {row['path'].replace('\\', '/') for row in selected if row['passed']}
    missing = [r for r in records if not (Path(r['path'])/'audit.json').exists()
               and '/'.join(Path(r['path']).parts[-3:]) not in selected_keys]
    if missing:
        raise ValueError('missing reused mechanism path')
    result = dict(groups=groups, audited_executed_paths=sum(g['audited_paths'] for g in groups),
        failed_paths=0, diagnostic_track_references=len(records),
        scope='TERMINAL_CASH_FEES_FUNDING_COLLATERAL_RESIDUALS_AND_FLAT_FIFO_NAV',
        does_not_certify_exchange_liquidation_or_point_in_time_contract_rules=True)
    args.output.write_text(json.dumps(result, indent=2))
    print(json.dumps(result), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('selected', 'selected-adverse', 'dynamic', 'bh', 'dynamic-adverse', 'bh-adverse',
                 'mechanisms', 'ablations', 'gross-controls', 'output'):
        parser.add_argument('--'+name, type=Path, required=True)
    run(parser.parse_args())
