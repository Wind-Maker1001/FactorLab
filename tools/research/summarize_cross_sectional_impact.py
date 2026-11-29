"""Aggregate identity-preserving target evidence without replaying accounts."""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd


def run(root, output):
    manifest = json.loads((root/'impact-manifest.json').read_text())
    definition = json.loads((root/'definition.json').read_text())
    parameters = {c['id']: c['parameters'] for c in definition['candidates']}
    beta = pd.read_parquet(root/'beta.parquet')
    rows, dates = [], set()
    for item in manifest['folds']:
        fold = item['fold']
        for member in item['members']:
            p = parameters[member['candidate']]
            if p['method'] not in ('notional_neutral', 'beta_neutral', 'risk_budget'):
                continue
            index = pd.to_datetime(np.load(root/fold['id']/'old'/'index.npy'), utc=True)
            for version, key in (('old', member['old_key']), ('new', member['new_key'])):
                weights = np.load(root/fold['id']/version/(key+'.npy'), mmap_mode='r')
                exposure = beta.reindex(index).to_numpy()
                longs, shorts = (weights > 1e-12).sum(axis=1), (weights < -1e-12).sum(axis=1)
                active = (longs+shorts) > 0
                one_side = active & ((longs == 0) | (shorts == 0))
                deficit = active & ((longs < p['k']) | (shorts < p['k']))
                net = weights.sum(axis=1)
                gross = np.abs(weights).sum(axis=1)
                unknown_beta = ((weights != 0) & ~np.isfinite(exposure)).any(axis=1)
                beta_net = np.where(weights == 0, 0., weights*exposure).sum(axis=1)
                for period in ('validation', 'test'):
                    start, end = map(pd.Timestamp, fold[period])
                    mask = (index >= start-pd.Timedelta(hours=1)) & (index < end)
                    affected_dates = [str(t.date()) for t in index[mask & deficit]]
                    if version == 'old' and period == 'test':
                        dates.update(affected_dates)
                    rows.append(dict(fold=fold['id'], id=member['id'], method=p['method'], version=version,
                        period=period, decisions=int(mask.sum()), active=int(active[mask].sum()),
                        underfilled=int(deficit[mask].sum()), single_side=int(one_side[mask].sum()),
                        net_violations=int((np.abs(net[mask]) > 1e-10).sum()),
                        beta_violations=int((np.abs(beta_net[mask]) > 1e-10).sum()),
                        missing_beta=int(unknown_beta[mask].sum()),
                        max_abs_net=float(np.abs(net[mask]).max()),
                        max_abs_beta=float(np.nanmax(np.abs(beta_net[mask]))),
                        max_gross=float(gross[mask].max()), affected_dates=affected_dates))
    output.mkdir(parents=True, exist_ok=True)
    table = pd.DataFrame(rows)
    table.to_parquet(output/'signed-target-impact.parquet', index=False)
    table.drop(columns='affected_dates').to_csv(output/'signed-target-impact.csv', index=False)
    aggregate = table.groupby(['version', 'period', 'method']).agg(
        identities=('id', 'size'), underfilled=('underfilled', 'sum'), single_side=('single_side', 'sum'),
        net_violations=('net_violations', 'sum'), beta_violations=('beta_violations', 'sum'),
        max_abs_net=('max_abs_net', 'max'), max_abs_beta=('max_abs_beta', 'max'),
        max_gross=('max_gross', 'max')).reset_index()
    aggregate.to_csv(output/'signed-target-aggregate.csv', index=False)
    summary = dict(identities=manifest['identities'], original_unique_targets=manifest['original_unique_targets'],
        changed_identities=manifest['changed_identities'],
        old_underfilled_test_dates=sorted(dates), old_underfilled_test_date_count=len(dates),
        old_underfilled_test_identities=int(table.loc[(table.version == 'old') & (table.period == 'test'), 'underfilled'].gt(0).sum()),
        old_single_side_test_identities=int(table.loc[(table.version == 'old') & (table.period == 'test'), 'single_side'].gt(0).sum()),
        original_selected_changed=sum(m['test_changed'] for f in manifest['folds'] for s in f['original_selected']
            for m in f['members'] if s['id'] == m['id']))
    (output/'impact-summary.json').write_text(json.dumps(summary, indent=2)+'\n')
    print(json.dumps(summary), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    run(args.root, args.output)
