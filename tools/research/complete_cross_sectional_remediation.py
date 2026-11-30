"""Execute frozen paired controls and summarize P11-05-F01 financial evidence."""
import argparse
from dataclasses import asdict, is_dataclass
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'src'))
import numpy as np
import pandas as pd

from factorlab.metrics.robustness import RobustnessOptions
from factorlab.research.cross_sectional_audit import audit_replay
from factorlab.research.cross_sectional_economics import replay_window, save_replay
from factorlab.research.cross_sectional_neutrality import (
    CASES, SIGNED_METHODS, compare_tracks, comparison_family, exposure_episodes,
    performance, realized_exposure,
)
from factorlab.research.cross_sectional_parallel import _load_inputs, bounded_results


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def save(path, value):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(value, indent=2, default=lambda v: asdict(v) if is_dataclass(v) else str(v), allow_nan=False)+'\n', encoding='utf-8')


def target_frame(root, key, symbols):
    root = Path(root)
    return pd.DataFrame(np.load(root/(key+'.npy'), mmap_mode='r'),
        index=pd.to_datetime(np.load(root/'index.npy', mmap_mode='r'), utc=True), columns=symbols)


def task_for(root, fold, identity, target, case, definition):
    values = np.ascontiguousarray(target.to_numpy(float))
    import hashlib
    key = hashlib.sha256(values.tobytes()).hexdigest()
    staged = root/fold['id']/'diagnostic-targets'
    staged.mkdir(parents=True, exist_ok=True)
    if not (staged/(key+'.npy')).exists():
        np.save(staged/(key+'.npy'), values, allow_pickle=False)
    if not (staged/'index.npy').exists():
        np.save(staged/'index.npy', target.index.as_unit('ns').asi8, allow_pickle=False)
    capture = root/'diagnostics'/fold['id']/identity/case['id']
    return dict(id=identity, fold=fold, input_root=str(root/'parallel-inputs'), target_root=str(staged),
        target_key=key, case=case, window=fold['test'], capture=str(capture))


def audit_saved(task, definition, funding):
    from factorlab.research.cross_sectional_remediation import audit_capture
    return audit_capture(task['capture'], task, funding, definition)


def diagnostic_tasks(root):
    manifest = load(root/'impact-manifest.json')
    definition = load(manifest['definition_path'])
    symbols = manifest['symbols']
    tasks, references = [], []
    for lock in load(root/'replay'/'selection-manifest.json'):
        fold = lock['fold']
        members = {row['id']: row for row in lock['members']}
        for method in SIGNED_METHODS:
            selected = lock['selections'][method]
            if not selected:
                raise ValueError('no valid validation candidate for '+method+' '+fold['id'])
            member = members[selected[0]['id']]
            target = target_frame(lock['target_root'], member['new_key'], symbols)
            # Same signed strategy's long sleeve: no replacement selection and no
            # rescaling. This is the causal corresponding long-only mechanism.
            controls = {f'method-{method}-longonly': target.clip(lower=0.)}
            gross = target.abs().sum(axis=1)
            positive = target.clip(lower=0.)
            # Use the signed strategy's eligible selected names, with an all-long
            # gross-matched control. No future realized exposure is consumed.
            selected_names = target.ne(0.)
            equal = selected_names.astype(float).div(selected_names.sum(axis=1).replace(0, np.nan), axis=0).fillna(0.)
            volatility = pd.read_parquet(root/'volatility.parquet').reindex_like(target)
            eligible_risk = selected_names & np.isfinite(volatility) & volatility.gt(0.)
            if (gross.gt(0.) & ~eligible_risk.any(axis=1)).any():
                raise ValueError('gross-matched inverse-volatility control has no eligible risk estimate')
            inv = eligible_risk.astype(float).div(volatility.where(eligible_risk)).fillna(0.)
            inv = inv.div(inv.sum(axis=1).replace(0, np.nan), axis=0).fillna(0.)
            controls[f'method-{method}-gross-equal'] = equal.mul(gross, axis=0)
            controls[f'method-{method}-gross-inverse_volatility'] = inv.mul(gross, axis=0)
            for identity, weights in controls.items():
                for case in definition['contract']['cost_cases']:
                    task = task_for(root, fold, identity, weights, case, definition)
                    tasks.append(task)
                    references.append(dict(track=identity, case=case['id'], fold=fold['id'], capture=task['capture']))
    save(root/'diagnostic-task-manifest.json', tasks)
    save(root/'diagnostic-track-paths.json', references)
    return tasks, definition


def verify_frozen(root):
    from factorlab.research.cross_sectional_remediation import verify_binding
    frozen = load(root/'supplemental-contract.json')
    verify_binding(frozen['input_binding'])
    verify_binding(frozen['artifact_binding'])


def run_diagnostics(root, workers):
    verify_frozen(root)
    tasks, definition = diagnostic_tasks(root)
    _, funding, _, _ = _load_inputs(str(root/'parallel-inputs'))
    pending = [task for task in tasks if not (Path(task['capture'])/'independent-audit.json').exists()]
    for task, outcome in bounded_results(pending, workers):
        receipt = audit_saved(task, definition, funding)
        print(json.dumps(dict(stage='diagnostic', fold=task['fold']['id'], id=task['id'], case=task['case']['id'], audit=receipt['passed'])), flush=True)
    save(root/'diagnostics-completed.json', dict(paths=len(tasks), newly_executed=len(pending)))


def selected_references(root):
    manifest = load(root/'impact-manifest.json')
    refs = []
    tests = load(root/'replay'/'test-task-manifest.json')
    captures = {(task['fold'], task['id'], task['case']['id']): task['capture'] for task in tests}
    for lock in load(root/'replay'/'selection-manifest.json'):
        members = {row['id']: row for row in lock['members']}
        fold = lock['fold']
        for policy in ('A', 'B')+SIGNED_METHODS:
            for rank, selected in enumerate(lock['selections'][policy], 1):
                member = members[selected['id']]
                track = f'{policy}-rank-{rank}' if policy in ('A', 'B') else 'method-'+policy
                for case in CASES:
                    capture = captures[(fold['id'], selected['id'], case)]
                    refs.append(dict(track=track, case=case, fold=fold['id'], capture=str(capture),
                        target_root=lock['target_root'], target_key=member['new_key']))
        for rank, selected in enumerate(lock['original_selected'], 1):
            for case in CASES:
                base = Path(manifest['original_root']) if case != 'adverse_funding' else Path(manifest['original_root']).parent/'p11-05-selected-adverse-20261130'
                capture = base/fold['id']/selected['id']/case
                refs.append(dict(track=f'original-rank-{rank}', case=case, fold=fold['id'], capture=str(capture),
                    target_root=str(root/fold['id']/'old'), target_key=members[selected['id']]['old_key']))
    return refs


def summarize(root):
    verify_frozen(root)
    manifest = load(root/'impact-manifest.json')
    definition = load(manifest['definition_path'])
    refs = selected_references(root)+load(root/'diagnostic-track-paths.json')
    parts, rows = {}, []
    market = pd.read_parquet(root/'market.parquet').iloc[:, 0].resample('D').apply(lambda x: (1+x).prod()-1)
    beta, prices = pd.read_parquet(root/'beta.parquet'), pd.read_parquet(root/'open.parquet')
    path_cache = {}
    for ref in refs:
        capture = Path(ref['capture'])
        daily = pd.read_csv(capture/'daily.csv', index_col=0, parse_dates=True)
        daily.index = pd.to_datetime(daily.index, utc=True).normalize()
        parts.setdefault((ref['track'], ref['case']), []).append(daily['return'])
        if str(capture) in path_cache:
            continue
        fills = pd.read_csv(capture/'fills.csv')
        summary = load(capture/'summary.json')
        evidence = dict(path=str(capture), fold=ref['fold'], case=ref['case'], fees=summary['fees'], funding=summary['funding'],
            slippage=float(fills.slippage_usdt.sum()), trades=len(fills),
            turnover_notional=float((fills.quantity*fills.price).sum()),
            unfilled_quantity=float(fills.unfilled.sum()))
        targets_path = capture/'targets.parquet'
        if targets_path.exists() or 'target_root' in ref:
            targets = (pd.read_parquet(targets_path) if targets_path.exists() else
                       target_frame(ref['target_root'], ref['target_key'], manifest['symbols']))
            snapshots = pd.read_parquet(capture/'snapshots.parquet')
            case = next(c for c in definition['contract']['cost_cases'] if c['id'] == ref['case'])
            exposures = realized_exposure(targets, fills, snapshots, beta, prices, delay_bars=case['delay_bars'])
            import hashlib
            exposure_root = root/'analysis'/'exposures'
            exposure_root.mkdir(parents=True, exist_ok=True)
            exposures.to_parquet(exposure_root/(hashlib.sha256(str(capture).encode()).hexdigest()+'.parquet'))
            for column in ('target_net', 'actual_net', 'target_beta', 'actual_beta', 'net_tracking_error', 'beta_tracking_error'):
                evidence[column] = dict(mean=float(exposures[column].mean()), maximum_absolute=float(exposures[column].abs().max()),
                    **exposure_episodes(exposures, column, 1e-10))
            for column in ('target_gross', 'actual_gross', 'reserved_utilization', 'concentration_hhi', 'max_absolute_weight', 'long_unfilled_weight', 'short_unfilled_weight'):
                evidence[column] = dict(mean=float(exposures[column].mean()), maximum=float(exposures[column].max()))
        path_cache[str(capture)] = evidence
        rows.append(evidence)
    tracks = {key: pd.concat(pieces).sort_index() for key, pieces in parts.items()}
    output = root/'analysis'
    output.mkdir(exist_ok=True)
    metrics = []
    for (track, case), returns in tracks.items():
        if len(returns) != 600 or returns.index.has_duplicates:
            raise ValueError('incomplete fold-reset track '+track+' '+case)
        returns.to_csv(output/(track+'-'+case+'-returns.csv'))
        metrics.append(dict(track=track, case=case, **performance(returns, market.reindex(returns.index))))
    options = RobustnessOptions(holding_days=7, **definition['contract']['inference'])
    family = load(root/'supplemental-contract.json')['comparison_family']
    comparisons = compare_tracks(tracks, family, options)
    comparisons.to_csv(output/'paired-financial-comparisons.csv', index=False)
    save(output/'performance.json', metrics)
    save(output/'path-exposure.json', rows)
    save(output/'track-paths.json', refs)
    audits = [load(p) for p in root.glob('**/independent-audit.json')]
    save(output/'financial-audit.json', dict(new_paths=len(audits), failed=sum(not a['passed'] for a in audits), tolerance_usdt=1e-6))
    print(json.dumps(dict(tracks=len(tracks), comparisons=len(comparisons), audits=len(audits), failed_audits=sum(not a['passed'] for a in audits))), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', required=True, choices=('family', 'diagnostics', 'summarize'))
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--workers', type=int, default=12)
    args = parser.parse_args()
    if args.stage == 'family':
        save(args.output/'comparison-family.json', comparison_family())
    elif args.stage == 'diagnostics':
        run_diagnostics(args.output, args.workers)
    else:
        summarize(args.output)


if __name__ == '__main__':
    main()
