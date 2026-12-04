"""Apply recovered historical settlements to completed, unfunded Grid accounts."""
import argparse
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

from factorlab.experiments.grid_funding import (
    account_overlay, position_settlements, read_csv, timestamp, write_csv,
)


def project_events(rows):
    """Use settlement fields only, never the source account's quantities/cashflows."""
    events = [(timestamp(row['time']), Decimal(row['mark_price']), Decimal(row['rate']), row['rate_type'])
              for row in rows]
    if len({time for time, _, _, _ in events}) != len(events):
        raise ValueError('duplicate settlement timestamp')
    if any(kind not in {'Regular', 'Special'} or mark <= 0 or not mark.is_finite() or not rate.is_finite()
           for _, mark, rate, kind in events):
        raise ValueError('invalid historical settlement')
    return sorted(events)


def run(study, settlements, output, compact):
    study, settlements, output, compact = map(Path, (study, settlements, output, compact))
    spec = json.loads((study / 'protocol.json').read_text())
    start, end = map(timestamp, spec['folds'][0]['test'])
    events = project_events(read_csv(settlements))
    coverage = dict(rows=len(events), regular=sum(e[3] == 'Regular' for e in events),
                    special=sum(e[3] == 'Special' for e in events))
    if coverage != dict(rows=279, regular=278, special=1):
        raise ValueError('recovered source differs from P7-R05 coverage')
    selected = [e for e in events if start <= e[0] < end]
    output.mkdir(parents=True, exist_ok=False)
    summaries, all_flows = [], []
    for arm in spec['arms']:
        account = study / 'grid/test' / arm
        trades, hourly = read_csv(account / 'fills.csv'), read_csv(account / 'hourly.csv')
        for scenario, scenario_events in (
            ('regular_only', [e for e in selected if e[3] == 'Regular']),
            ('special_applicable', selected)):
            flows = position_settlements(trades, scenario_events)
            result = account_overlay(trades, hourly, flows, output / arm / scenario)
            summaries.append(dict(arm=arm, scenario=scenario, events=len(flows),
                nonzero_events=sum(r['funding'] != 0 for r in flows),
                terminal_inventory=hourly[-1]['inventory'],
                adjusted_return=result['adjusted_profit'] / Decimal(1000), **result))
            all_flows.extend(dict(arm=arm, scenario=scenario, **flow) for flow in flows)
    write_csv(output / 'summary.csv', summaries)
    receipt = dict(status='COMPLETED_NONFEEDBACK_OVERLAY', qualification=spec['qualification'],
        source=dict(path=settlements.as_posix(), sha256=sha256(settlements.read_bytes()).hexdigest(),
            recovery='Retained P7-R09 real input, original Git introduction ac3505faa13f2cc9533fb13ba16551c4d521cd36; available at 433cd82',
            archive_index='docs/validation/history/README.md#p13-04',
            original_provenance='433cd82:docs/validation/p7-r05/sources.json',
            fields=['time', 'rate', 'mark_price', 'rate_type'], coverage=coverage,
            special=[dict(time=t.isoformat(), mark_price=str(p), rate=str(r), rate_type=k)
                     for t,p,r,k in events if k == 'Special']),
        window=spec['folds'][0]['test'], test_events=len(selected),
        test_special_events=sum(e[3] == 'Special' for e in selected),
        special_applicability='Explicit inclusion sensitivity; recovered Special is outside Test, so both scenarios coincide',
        settlement_order='strictly earlier fills only; settlement before exact-tie fill',
        feedback=False, accounts_replayed=0,
        summaries=summaries)
    compact.mkdir(parents=True, exist_ok=True)
    (compact / 'traded-grid-funding.json').write_text(json.dumps(receipt, indent=2, default=str, allow_nan=False)+'\n', encoding='utf-8')
    write_csv(compact / 'traded-grid-funding-events.csv', all_flows)
    print(json.dumps(receipt, indent=2, default=str))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('study', 'settlements', 'output', 'compact'):
        parser.add_argument('--' + name, required=True)
    args = parser.parse_args()
    run(args.study, args.settlements, args.output, args.compact)
