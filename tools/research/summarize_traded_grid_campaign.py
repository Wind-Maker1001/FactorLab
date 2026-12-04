"""Retain compact frozen Grid evidence without copying reconstructible replay payloads."""
import argparse
import json
from pathlib import Path

import pandas as pd


def summarize(study, output):
    study, output = Path(study), Path(output)
    summary = json.loads((study / 'summary.json').read_text())
    records, searches = [], {}
    panels = []
    for family in ('fixed', 'trend', 'risk'):
        source = study / 'grid/f1' / family
        selection = json.loads((source / 'selection.json').read_text())
        searches[family] = dict(selected_id=selection['selected_id'], mapping=selection['mapping'],
            search=selection['search'], overfitting=json.loads((source / 'overfitting.json').read_text()))
        for candidate in selection['search']['candidates']:
            metrics = candidate.get('metrics', {})
            records.append(dict(family=family, candidate_id=candidate['candidate_id'],
                selected=candidate['candidate_id'] == selection['selected_id'],
                status=candidate['status'], reason=candidate.get('reason', ''),
                parameters=json.dumps(candidate['parameters'], sort_keys=True),
                mean_net_daily_return=candidate.get('mean_net_daily_return'),
                net_return=metrics.get('net_return'), fills=metrics.get('fills'),
                sharpe=metrics.get('sharpe'), average_exposure=metrics.get('average_exposure')))
        panel = pd.read_csv(source / 'candidate_daily.csv')
        panels.append(panel.rename(columns={column: family + ':' + column for column in panel.columns[1:]}).set_index(panel.columns[0]))
    terminal = {}
    for arm in summary['metrics']['grid']:
        hourly = pd.read_csv(study / 'grid/test' / arm / 'hourly.csv')
        terminal[arm] = hourly.iloc[-1][['equity', 'cash', 'inventory', 'unrealized', 'realized_gross']].to_dict()
    receipt = dict(source_commit='0cce077a459d1f39add3dcc62f23d9a886659480',
        study_status=summary['status'], dispatch_status='FAILED_DECLARED_DIRECTORY_OUTPUT_AFTER_ACCOUNT_COMPLETION',
        qualification=summary['qualification'], protocol=summary['protocol'], summary=summary,
        selection_lock=json.loads((study / 'selection-lock.json').read_text()), searches=searches,
        inference=json.loads((study / 'inference.json').read_text()), terminal=terminal,
        funding_overlay=dict(status='UNAVAILABLE_EVENT_LEVEL_INPUT_NOT_BOUND',
            existing_coverage_receipt='docs/validation/p7-r05/coverage.json',
            reused_original_account_overlay_usdt=4.282894,
            reason='Aggregate old-account receipts do not identify new-account settlement cashflows; no imputed marks/rates'))
    output.mkdir(parents=True, exist_ok=True)
    (output / 'traded-grid-evidence.json').write_text(json.dumps(receipt, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    pd.DataFrame(records).to_csv(output / 'traded-grid-candidates.csv', index=False)
    pd.concat(panels, axis=1).to_csv(output / 'traded-grid-validation-daily.csv', index_label='date')
    print(json.dumps(dict(trials=len(records), terminal=terminal), indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--study', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--followup', help='Completed installed robustness/stress dispatch')
    args = parser.parse_args()
    summarize(args.study, args.output)
    if args.followup:
        import numpy as np
        root, destination = Path(args.followup), Path(args.output)
        state = json.loads((root / 'state.json').read_text())
        stress = json.loads((root / 'local/grid-cost-stress/study/result.json').read_text())
        comparisons = {}
        for arm in ('A', 'D'):
            original = pd.read_csv(Path(args.study) / 'grid/test' / arm / 'daily.csv')
            baseline = pd.read_parquet(root / 'local/grid-cost-stress/study' / arm / '0/baseline/daily.parquet')
            np.testing.assert_allclose(original.equity, baseline.equity, rtol=0, atol=1e-9)
            np.testing.assert_allclose(original['return'], baseline['return'], rtol=0, atol=1e-14)
            comparisons[arm] = dict(daily_equity_max_error=float(np.max(np.abs(original.equity.to_numpy()-baseline.equity.to_numpy()))),
                daily_return_max_error=float(np.max(np.abs(original['return'].to_numpy()-baseline['return'].to_numpy()))))
        for run in stress['runs']:
            run['diagnostics'].pop('lifecycle', None)
        receipt = dict(dispatch=state, baseline_composition=comparisons, stress=stress,
            robustness={name: json.loads((root / 'local/grid-robustness' / (name+'.json')).read_text())
                        for name in ('definition', 'surface', 'stability', 'selections', 'search')})
        (destination / 'traded-grid-followup.json').write_text(json.dumps(receipt, indent=2, allow_nan=False)+'\n', encoding='utf-8')
