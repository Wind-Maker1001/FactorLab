"""Frozen offline study: reuse validation accounts, lock choices, then replay Test."""
from __future__ import annotations

import argparse
from dataclasses import asdict, replace
import json
from pathlib import Path
from time import perf_counter

import numpy as np
import pandas as pd
from scipy.stats import norm

from factorlab.evaluation.research import EvaluationContext, ResearchEvaluation
from factorlab.experiments.regime_optimization_study import identity, save_account, write
from factorlab.metrics.robustness import RobustnessOptions, holm_adjust, mean_uncertainty
from factorlab.research.cross_sectional_data import load_public_panel
from factorlab.research.objectives import (
    FrozenObjective, ObjectiveTerm, objective_search_evidence, trial_panel,
)
from factorlab.research.parameter_stability import (
    ParameterAxis, StabilityRule, cross_window_stability, diagnose_stability,
)
from factorlab.research.parameter_surface import Candidate, SurfaceContext, account_row, surface_json
from factorlab.research.regime_optimization import ParameterMapping, ResearchFold, validate_folds
from factorlab.research.regime_replay import AccountReplay, RegimeReplay
from factorlab.research.multi_mechanism_signals import candidates as signal_definitions


def candidates(spec, kind):
    return tuple(Candidate(kind, entry['id'], {k: v for k, v in entry.items() if k != 'id'})
                 for entry in spec['candidates'][kind])


def mapping(identifier):
    return ParameterMapping((identifier,) * 3, identifier)


def extract(candidate, context, account, benchmark, capital, receipt):
    return account_row(candidate, context, account.daily, account.fills, capital=capital,
        source_receipt=receipt, benchmark=benchmark.reindex(account.daily.index),
        fees=account.metrics['fees'], transaction_cost=account.metrics['transaction_cost'])


def read_account(root):
    daily = pd.read_csv(root / 'daily.csv', index_col=0, parse_dates=True)
    daily.index = pd.to_datetime(daily.index, utc=True)
    fills = pd.read_csv(root / 'fills.csv')
    return AccountReplay(daily, fills, json.loads((root / 'metrics.json').read_text()), pd.DataFrame())


def freeze_selection(spec, rows, axes, rule):
    """Return complete policy family, full trial evidence and immutable choices."""
    ctx = rows[0].context
    objectives = tuple(FrozenObjective(candidate_declarations=tuple(r.candidate for r in rows),
        context=ctx, terms=tuple(ObjectiveTerm(**t) for t in declaration['terms']),
        objective_id=declaration['objective_id'], mode=declaration['mode']) for declaration in spec['objectives'])
    selections = {o.objective_id: o.select(rows) for o in objectives}
    stability = diagnose_stability(rows, axes, rule)
    selections['stable'] = dict(selected_id=stability['representative_id'],
        status='SELECTED' if stability['representative_id'] else 'NO_STABLE_REGION',
        rule=asdict(rule))
    evidence = objective_search_evidence(objectives, rows,
        search_id=f"{spec['study_id']}/{rows[0].candidate.strategy_id}/{ctx.window_id}",
        scope='all three objectives plus stable-region policy; candidate x policy declarations')
    stable_ids = {k for region in stability['regions'] for k in region}
    records = list(evidence.candidates)
    for row in rows:
        key = row.candidate.candidate_id
        record = dict(candidate_id=json.dumps(['stable', key]), base_candidate_id=key,
                      selectable=True, parameters=dict(row.candidate.coordinates),
                      objective_identity=identity(asdict(rule)),
                      status='COMPLETED' if key in stable_ids else 'NOT_COMPARED')
        if key not in stable_ids:
            record['reason'] = 'not a member of a qualifying stable region'
        records.append(record)
    evidence = replace(evidence, candidates=tuple(records))
    return selections, stability, evidence


def overfitting(rows, daily, evidence, spec):
    panel = trial_panel(evidence, daily)
    panel.index = panel.index.tz_localize(None)
    ctx = rows[0].context
    evaluation = EvaluationContext(dataset_id=ctx.dataset_id, universe_id='BTCUSDT,ETHUSDT',
        label='not_used', label_id='not_used', benchmark_id=ctx.benchmark_id,
        calendar=tuple(panel.index.strftime('%Y-%m-%d')), holding_days=1,
        periods_per_year=ctx.periods_per_year, source_kind='REAL_CANDIDATE')
    result = ResearchEvaluation(evaluation).overfitting(evidence.search_id, panel, search=evidence,
        partitions=spec['overfitting']['partitions'],
        benchmark_sharpe=spec['overfitting']['benchmark_annual_sharpe']/np.sqrt(ctx.periods_per_year))
    # Full daily panel is persisted separately; avoid duplicating it in evidence.
    payload = result.to_dict()
    payload['tables'].pop('daily')
    return payload


def validate_protocol(spec, source_spec, folds):
    """This demonstration adapts only the actual pre-existing fixed accounts."""
    definitions = {d['id']: d for d in signal_definitions()}
    expected = dict(grid=[dict(id=str(v), entry_factor=v) for v in source_spec['grid_entry_factors']],
        signal=[dict(id=k, horizon_multiplier=definitions[k]['short_hours']/24)
                for k in source_spec['signal_candidates']])
    if spec['candidates'] != expected or spec['diagnostic_candidates']:
        raise ValueError('demonstration requires exact source fixed candidates and no extra diagnostics')
    if any(definitions[k]['long_hours']/168 != definitions[k]['short_hours']/24
           for k in source_spec['signal_candidates']):
        raise ValueError('signal definitions do not have a common horizon multiplier')
    selected = spec['validation_sources']
    known = {f.fold_id for f in folds}
    if (len(set(selected)) != len(selected) or set(selected) != known
            or spec['selection_window'] not in selected):
        raise ValueError('exact uniquely declared source windows required')
    test_start, test_end = map(pd.Timestamp, spec['test'])
    if not test_start < test_end or any(f.validation_end > test_start for f in folds):
        raise ValueError('Test must follow every inspected validation window')


def run_study(data, source, specification, output, *, test_source=None):
    begin = perf_counter()
    spec = json.loads(Path(specification).read_text())
    source_spec = json.loads(Path(spec['source_protocol']).read_text())
    folds = validate_folds([ResearchFold(f['id'], *f['train'], *f['validation'], *f['test'])
                            for f in source_spec['folds']])
    validate_protocol(spec, source_spec, folds)
    if spec['data_version'] != source_spec['data_version']:
        raise ValueError('source account data version differs')
    if spec['cost_definition'] != ('10000 USDT initial capital; net of funding, 3bps fee, '
                                    '2bps adverse slippage; no terminal liquidation'):
        raise ValueError('this demonstration requires the declared source cost contract')
    execution = source_spec['execution']
    if (execution['capital'], execution['fee_rate'], execution['slippage_bps'], execution['terminal_liquidation']) != (10000., .0003, 2., False):
        raise ValueError('source execution costs differ from frozen protocol')
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    protocol_id = identity(spec)
    source = Path(source)
    recorded = json.loads((source / 'protocol.json').read_text())
    # Source protocol.json stores the complete source specification.
    if identity(recorded) != identity(source_spec):
        raise ValueError('source account protocol differs from declared specification')
    write(output / 'protocol.json', spec)
    panel = load_public_panel(data, spec['data_version'], symbols=source_spec['symbols'])
    engine = RegimeReplay(panel, source_spec)
    close = panel.field('close')['BTCUSDT']
    benchmark = close.resample('D').last().pct_change(fill_method=None)
    rule = StabilityRule(**spec['stability'])
    selections, all_rows, validations = {}, [], {}
    for kind in ('grid', 'signal'):
        declared = candidates(spec, kind)
        axes = tuple(ParameterAxis(**a) for a in spec['axes'][kind])
        diagnostics = []
        validations[kind] = {}
        for fold in folds:
            if fold.fold_id not in spec['validation_sources']:
                continue
            ctx = SurfaceContext(spec['data_version'], fold.fold_id, 'VALIDATION',
                fold.validation_start.isoformat(), fold.validation_end.isoformat(), 'ALL',
                spec['cost_definition'], 'BTCUSDT daily close', qualification=spec['qualification'])
            rows, returns = [], {}
            # The existing fixed search ledger identifies every candidate account.
            source_selection = json.loads((source/kind/fold.fold_id/'fixed'/'selection.json').read_text())
            source_candidates = {r['candidate_id']: r for r in source_selection['search']['candidates']}
            for candidate in declared:
                record = source_candidates[candidate.candidate_id]
                if record['status'] != 'COMPLETED' or record['parameters'] != json.loads(json.dumps(asdict(mapping(candidate.candidate_id)))):
                    raise ValueError('source fixed candidate identity or status differs')
                account_key = identity(mapping(candidate.candidate_id))
                account = read_account(source/kind/fold.fold_id/'replays'/account_key)
                receipt = f'p19-06/{kind}/{fold.fold_id}/replays/{account_key};protocol={identity(source_spec)}'
                row = extract(candidate, ctx, account, benchmark, execution['capital'], receipt)
                rows.append(row)
                returns[candidate.candidate_id] = account.daily['return']
            selections_at_window, stability, evidence = freeze_selection(spec, rows, axes, rule)
            diagnostics.append(stability)
            all_rows.extend(rows)
            returns = pd.DataFrame(returns)
            target = output/kind/fold.fold_id
            write(target/'stability.json', stability)
            write(target/'selection.json', selections_at_window)
            write(target/'search.json', evidence)
            write(target/'overfitting.json', overfitting(rows, returns, evidence, spec))
            returns.to_csv(target/'candidate_daily.csv', index_label='timestamp')
            validations[kind][fold.fold_id] = stability
            if fold.fold_id == spec['selection_window']:
                selections[kind] = selections_at_window
        write(output/kind/'cross-window.json', cross_window_stability(diagnostics))
    # This lock is written before constructing or executing any held-out account.
    lock = dict(protocol_identity=protocol_id, selections=selections,
                candidate_declarations=spec['candidates'], test=spec['test'])
    write(output/'selection-lock.json', lock)
    if test_source is not None:
        test_source = Path(test_source)
        previous_lock = json.loads((test_source/'selection-lock.json').read_text())
        if (previous_lock['protocol_identity'] != protocol_id
                or previous_lock['candidate_declarations'] != lock['candidate_declarations']
                or previous_lock['test'] != lock['test']
                or {k:{p:s['selected_id'] for p,s in v.items()} for k,v in previous_lock['selections'].items()}
                   != {k:{p:s['selected_id'] for p,s in v.items()} for k,v in selections.items()}):
            raise ValueError('reused Test accounts require identical protocol and frozen selections')
        write(output/'reused-test-source.json', dict(source_protocol=protocol_id,
            source_selection_lock=identity(previous_lock), source=str(test_source)))
    summary, accounts, comparisons = {}, {}, []
    test_start, test_end = spec['test']
    for kind in ('grid', 'signal'):
        ctx = SurfaceContext(spec['data_version'], 'heldout', 'TEST', test_start, test_end,
            'ALL', spec['cost_definition'], 'BTCUSDT daily close', qualification=spec['qualification'])
        axes = tuple(ParameterAxis(**a) for a in spec['axes'][kind])
        rows, accounts[kind] = [], {}
        for candidate in candidates(spec, kind):
            schedule = pd.DataFrame({'candidate':candidate.candidate_id, 'risk':1.}, index=engine.close.index)
            if test_source is None:
                account = engine.run(kind, schedule, test_start, test_end)
                save_account(output/kind/'test'/candidate.candidate_id, account)
                account_lock = identity(lock)
            else:
                import shutil
                account_root = test_source/kind/'test'/candidate.candidate_id
                account = read_account(account_root)
                destination = output/kind/'test'/candidate.candidate_id
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(account_root, destination)
                account_lock = identity(previous_lock)
            accounts[kind][candidate.candidate_id] = account
            receipt = f"{spec['study_id']}/{kind}/test/{candidate.candidate_id};lock={account_lock}"
            rows.append(extract(candidate, ctx, account, benchmark, execution['capital'], receipt))
            print(f'{kind}/test/{candidate.candidate_id} completed: {account.metrics["fills"]} fills', flush=True)
        all_rows.extend(rows)
        # Test diagnostics describe the frozen neighborhood; they cannot reselect.
        test_stability = diagnose_stability(rows, axes, rule)
        test_stability['representative_id'] = None
        test_stability['interpretation'] = 'descriptive Test topology only; no reselection'
        write(output/kind/'test-stability.json', test_stability)
        by_id = {r.candidate.candidate_id:r for r in rows}
        summary[kind] = {}
        for policy, selection in selections[kind].items():
            key = selection['selected_id']
            summary[kind][policy] = dict(candidate_id=key, status=selection['status'],
                test_metrics={k:asdict(v) for k,v in by_id[key].metrics.items()} if key else None,
                validation_neighborhood=validations[kind][spec['selection_window']]['diagnostics'].get(key),
                test_neighborhood=test_stability['diagnostics'].get(key))
        baseline = selections[kind]['original']['selected_id']
        for policy in ('composite', 'stable', 'pareto'):
            key = selections[kind][policy]['selected_id']
            if key is None or baseline is None:
                comparisons.append(dict(kind=kind, policy=policy, status='NOT_COMPUTABLE',
                                        reason='no frozen representative', primary=policy=='composite', one_sided_p=None))
                continue
            difference = accounts[kind][key].daily['return'] - accounts[kind][baseline].daily['return']
            result = mean_uncertainty(difference.to_numpy(), signal_dates=len(difference),
                options=RobustnessOptions(**spec['inference']), identity=f'{kind}:{policy}-original')
            stat = result['hac_statistic']
            p = float(norm.sf(stat)) if np.isfinite(stat) else None
            comparisons.append(dict(kind=kind, policy=policy, primary=policy=='composite',
                                    one_sided_p=p, **result))
    for primary in (True, False):
        family = [c for c in comparisons if c['primary'] == primary]
        adjusted = holm_adjust([np.nan if c['one_sided_p'] is None else c['one_sided_p'] for c in family],
                               family_size=len(family))
        for result, p in zip(family, adjusted):
            result['holm_p'] = float(p) if np.isfinite(p) else None
    (output/'surface.json').write_text(surface_json(all_rows)+'\n', encoding='utf-8')
    write(output/'summary.json', summary)
    write(output/'comparisons.json', comparisons)
    write(output/'performance.json', dict(seconds=perf_counter()-begin,
        reused_validation_accounts=sum(len(candidates(spec, k))*len(spec['validation_sources']) for k in selections),
        new_test_accounts=sum(len(v) for v in accounts.values()) if test_source is None else 0,
        reused_test_accounts=sum(len(v) for v in accounts.values()) if test_source is not None else 0,
        diagnostic_candidates=len(spec['diagnostic_candidates']), protocol_identity=protocol_id, rows=len(all_rows)))
    print(f'complete: {output}', flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument('--data', required=True)
    parser.add_argument('--validation-source', required=True)
    parser.add_argument('--specification', default='configs/research/p19_08_parameter_robustness.json')
    parser.add_argument('--output', required=True)
    parser.add_argument('--test-source', help='reuse completed accounts only under identical protocol and selections')
    args = parser.parse_args(argv)
    run_study(args.data, args.validation_source, args.specification, args.output, test_source=args.test_source)


if __name__ == '__main__':
    main()
