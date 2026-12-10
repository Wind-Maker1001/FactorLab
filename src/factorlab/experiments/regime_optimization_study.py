"""Predeclared causal regime study using existing Grid and signal accounts."""
from __future__ import annotations

import argparse
from dataclasses import asdict, is_dataclass
from hashlib import sha256
import json
from pathlib import Path
from time import perf_counter

import numpy as np
import pandas as pd
from scipy.stats import norm

from factorlab.evaluation.research import EvaluationContext, ResearchEvaluation
from factorlab.market.regime import RegimeSpecification, fit_regime_classifier, regime_diagnostics
from factorlab.metrics.robustness import RobustnessOptions, mean_uncertainty, holm_adjust, bootstrap_uncertainty
from factorlab.metrics.overfitting import sharpe_summary
from factorlab.research.cross_sectional_data import load_public_panel
from factorlab.research.regime_optimization import (
    ResearchFold, FrozenFoldPolicy, ParameterMapping, parameter_mappings,
    SelectionError, select_candidates, validate_folds,
)
from factorlab.research.regime_replay import RegimeReplay, mapping_schedule


def portable(value):
    if is_dataclass(value):
        return portable(asdict(value))
    if isinstance(value, dict):
        return {str(k): portable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [portable(v) for v in value]
    if isinstance(value, (float, np.floating)):
        return float(value) if np.isfinite(value) else None
    if isinstance(value, (np.integer, np.bool_)):
        return value.item()
    if isinstance(value, (pd.Timestamp, Path)):
        return str(value)
    return value


def identity(value):
    return sha256(json.dumps(portable(value), sort_keys=True, allow_nan=False).encode()).hexdigest()


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(portable(value), indent=2, allow_nan=False) + '\n', encoding='utf-8')


def save_account(root, account):
    root.mkdir(parents=True, exist_ok=False)
    account.daily.to_csv(root / 'daily.csv', index_label='timestamp')
    account.fills.to_csv(root / 'fills.csv', index=False)
    account.events.to_csv(root / 'events.csv', index=False)
    write(root / 'metrics.json', account.metrics)
    if account.audit is not None:
        from factorlab.research.paper import _write
        account.audit['daily'].to_csv(root / 'hourly.csv', index=False)
        account.audit['funding_ledger'].to_csv(root / 'funding.csv', index=False)
        _write(root / 'account-audit.json', account.audit['result'])
        _write(root / 'order-events.json', [asdict(event) for event in account.audit['order_events']])


def diagnose(selection, root, spec):
    returns = selection.returns.copy()
    returns.index = pd.to_datetime(returns.index, utc=True).tz_localize(None).normalize()
    context = EvaluationContext(dataset_id=spec['data_version'], universe_id=','.join(spec['symbols']),
        label='not_used', label_id='not_used', benchmark_id='fixed_parameters',
        calendar=tuple(returns.index.strftime('%Y-%m-%d')), holding_days=1,
        periods_per_year=365, source_kind=(
            'SYNTHETIC' if spec['qualification'] == 'CONDITIONAL_SYNTHETIC' else 'REAL_CANDIDATE'))
    result = ResearchEvaluation(context).overfitting(selection.search.search_id, returns,
        search=selection.search, partitions=spec['overfitting']['partitions'],
        benchmark_sharpe=spec['overfitting']['benchmark_annual_sharpe']/np.sqrt(365))
    write(root / 'overfitting.json', result.to_dict())
    write(root / 'selection.json', dict(selected_id=selection.selected_id,
        mapping=selection.selected, search=selection.search))
    returns.to_csv(root / 'candidate_daily.csv', index_label='date')


def select_fold(engine, kind, fold, classifier, spec, root, protocol_id, replay_source=None,
                *, workers=1):
    states = classifier.transform(engine.close[spec['regime_asset']])
    valid = states.loc[(states.index >= fold.validation_start) & (states.index < fold.validation_end)]
    counts = valid.trend.value_counts().to_dict()
    counts = {s: int(counts.get(s, 0)) for s in ('UP', 'DOWN', 'RANGE')}
    ids = ([str(v) for v in spec['grid_entry_factors']] if kind == 'grid'
           else spec['signal_candidates'])
    write(root / 'fit-and-support.json', dict(classifier=classifier, trend_counts=counts,
        high_volatility_count=int(valid.volatility.eq('HIGH').sum()),
        minimum_observations=spec['minimum_state_observations']))
    cache, calls, prepared, failures = {}, [], {}, {}

    def reusable_source(key):
        if replay_source is None:
            return None
        source = replay_source / key
        required = ['metrics.json']
        if engine.output_level == 'audit':
            required += ['hourly.csv', 'funding.csv', 'account-audit.json', 'order-events.json']
        return source if all((source / name).is_file() for name in required) else None

    def evaluate(mapping):
        key = identity(mapping)
        if key in failures:
            raise failures[key]
        if key not in cache:
            begin = perf_counter()
            schedule = mapping_schedule(states, mapping)
            source = reusable_source(key)
            if source is not None:
                from factorlab.research.regime_replay import AccountReplay
                daily = pd.read_csv(source / 'daily.csv', index_col=0, parse_dates=True)
                daily.index = pd.to_datetime(daily.index, utc=True)
                account = AccountReplay(daily, pd.DataFrame(),
                    json.loads((source / 'metrics.json').read_text()), pd.DataFrame())
            elif key in prepared:
                account = prepared.pop(key)
            else:
                account = engine.run(kind, schedule, fold.validation_start, fold.validation_end)
            replay_seconds = account.metrics.pop('seconds', perf_counter()-begin)
            account.daily['return'].attrs = account.metrics
            sample = account.daily['return'].copy()
            sample.attrs = account.metrics
            if source is not None:
                import shutil
                shutil.copytree(source, root / 'replays' / key)
            else:
                save_account(root / 'replays' / key, account)
            cache[key] = sample
            calls.append(dict(policy=key, seconds=replay_seconds, **account.metrics))
            write(root / 'performance.json', calls)
            print(f'{kind}/{fold.fold_id}/validation/{len(calls)} complete', flush=True)
        return cache[key].copy()
    receipts = dict(protocol=protocol_id, data_version=spec['data_version'],
        classifier=identity(classifier), support=identity(dict(counts=counts,
        minimum=spec['minimum_state_observations'])))
    def choose(name, options):
        write(root / name / 'declared-search.json', {
            'search_id': f'p19-06/{kind}/{fold.fold_id}/{name}',
            'source_receipts': receipts,
            'candidates': [{'candidate_id': key, 'parameters': value,
                            'status': 'UNFINISHED', 'reason': 'selection not completed'}
                           for key, value in options.items()]})
        if workers > 1:
            from concurrent.futures import ProcessPoolExecutor
            from multiprocessing import get_context
            missing = {}
            for mapping in options.values():
                key = identity(mapping)
                source = reusable_source(key)
                if key not in cache and key not in failures and source is None:
                    missing[key] = mapping
            pending = list(missing.items())
            if pending:
                with ProcessPoolExecutor(max_workers=workers, mp_context=get_context('spawn')) as pool:
                    for offset in range(0, len(pending), workers):
                        batch = pending[offset:offset + workers]
                        futures = [pool.submit(_replay_account, (engine, kind,
                            mapping_schedule(states, mapping), fold.validation_start,
                            fold.validation_end)) for _, mapping in batch]
                        for (key, mapping), future in zip(batch, futures):
                            try:
                                prepared[key] = future.result()
                            except Exception as error:
                                failures[key] = error
                            else:
                                evaluate(mapping)
        try:
            selection = select_candidates(options, evaluate,
                search_id=f'p19-06/{kind}/{fold.fold_id}/{name}', scope=f'{kind}/{name}',
                window_id=f'{fold.fold_id}/validation', source_receipts=receipts)
        except SelectionError as exc:
            write(root / name / 'failed-search.json', exc.search)
            exc.returns.to_csv(root / name / 'candidate_daily.csv', index_label='date')
            raise
        diagnose(selection, root / name, spec)
        return selection
    fixed = choose('fixed', {c: ParameterMapping((c,c,c), c) for c in ids})
    baseline = fixed.selected.fallback_id
    trend = choose('trend', parameter_mappings(ids, baseline, counts, spec['minimum_state_observations']))
    risk_support = int(valid.volatility.eq('HIGH').sum())
    risk = choose('risk', {str(v): ParameterMapping((baseline,)*3, baseline,
        high_risk_multiplier=v if risk_support >= spec['minimum_state_observations'] else 1.)
        for v in spec['high_volatility_risk_multipliers']})
    policy = FrozenFoldPolicy(fold, classifier, baseline, trend.selected.trend_mapping,
                              risk.selected.high_risk_multiplier)
    a, d = evaluate(policy.mapping('A')), evaluate(policy.mapping('D'))
    exposure_a, exposure_d = a.attrs['average_exposure'], d.attrs['average_exposure']
    static = float(np.clip(exposure_d/exposure_a, 0, 1)) if exposure_a else 0.
    write(root / 'frozen.json', dict(policy=policy, static_scale=static,
        static_status='OK' if exposure_a else 'NO_BASELINE_EXPOSURE',
        train_diagnostics=regime_diagnostics(states.loc[(states.index >= fold.train_start)
                                                        & (states.index < fold.train_end)]),
        validation_diagnostics=regime_diagnostics(valid), state_counts=counts,
        high_volatility_support=risk_support, unique_validation_replays=len(cache)))
    return policy, static


def paired_risk_difference(sample, metric):
    """Same-row resampling preserves cross-arm dependence, including risk tails."""
    def value(returns):
        if metric == 'sharpe':
            result = sharpe_summary(returns, periods_per_year=365).annualized_sharpe
            return np.nan if result is None else result
        if metric == 'max_drawdown':
            equity = np.r_[1., np.cumprod(1 + returns)]
            return float(np.max(1 - equity / np.maximum.accumulate(equity)))
        losses = np.sort(-returns)[::-1]
        count = .05 * len(losses)
        whole = int(count)
        return float((losses[:whole].sum() + (count-whole)*losses[whole]) / count)
    return value(sample[:, 0]) - value(sample[:, 1])


def paired_inference(accounts, spec):
    options = RobustnessOptions(**spec['inference'])
    rows = []
    for kind, arms in accounts.items():
        for contrast in ['D-A'] + spec['secondary_contrasts']:
            left, right = contrast.split('-')
            pair = pd.concat([arms[left].daily['return'].rename(left),
                              arms[right].daily['return'].rename(right)], axis=1)
            if pair.isna().any().any():
                raise ValueError('paired study calendar must be complete and identical')
            difference = (pair[left] - pair[right]).to_numpy()
            estimate = mean_uncertainty(difference, signal_dates=len(pair), options=options,
                                         identity=kind+':'+contrast)
            statistic = estimate['hac_statistic']
            one_sided = float(norm.sf(statistic)) if np.isfinite(statistic) else np.nan
            stationary = bootstrap_uncertainty(difference, np.mean,
                mean_block_length=spec['stationary_mean_block_length'],
                repetitions=options.bootstrap_repetitions, random_seed=options.random_seed,
                confidence_level=options.confidence_level, identity=kind+':'+contrast)
            risk_intervals = {metric: bootstrap_uncertainty(pair.to_numpy(),
                lambda sample, metric=metric: paired_risk_difference(sample, metric),
                mean_block_length=spec['stationary_mean_block_length'],
                repetitions=options.bootstrap_repetitions, random_seed=options.random_seed,
                confidence_level=options.confidence_level,
                identity=kind+':'+contrast+':'+metric)
                for metric in ('sharpe', 'max_drawdown', 'cvar95')}
            rows.append(dict(kind=kind, contrast=contrast, primary=contrast=='D-A',
                             one_sided_p=one_sided, **estimate, stationary=stationary,
                             paired_risk_intervals=risk_intervals))
    for primary in (True, False):
        selected = [r for r in rows if r['primary'] == primary]
        adjusted = holm_adjust([r['one_sided_p'] for r in selected], family_size=len(selected))
        for row, p in zip(selected, adjusted):
            row['holm_p'] = p
            row['reject'] = bool(p < spec['primary']['alpha']) if np.isfinite(p) else None
    return rows


def _replay_account(task):
    engine, kind, schedule, start, end = task
    begin = perf_counter()
    account = engine.run(kind, schedule, start, end)
    account.metrics['seconds'] = perf_counter() - begin
    return account


def run_study(data_root, specification, output, *, validation_source=None, workers=1,
              output_level='summary'):
    from factorlab.experiments.research_resources import peak_rss_bytes as peak_rss
    if type(workers) is not int or not 1 <= workers <= 2:
        raise ValueError('research account workers must be 1 or 2')
    started = perf_counter()
    spec = json.loads(Path(specification).read_text(encoding='utf-8'))
    protocol_id = identity(spec)
    if validation_source is not None:
        validation_source = Path(validation_source)
        if identity(json.loads((validation_source / 'protocol.json').read_text())) != protocol_id:
            raise ValueError('validation replay source protocol differs')
    root = Path(output)
    root.mkdir(parents=True, exist_ok=False)
    write(root / 'protocol.json', spec)
    write(root / 'status.json', dict(status='RUNNING', protocol=protocol_id))
    folds = validate_folds(tuple(ResearchFold(f['id'], *f['train'], *f['validation'], *f['test'])
                                  for f in spec['folds']))
    panel = load_public_panel(data_root, spec['data_version'], symbols=spec['symbols'])
    engine = RegimeReplay(panel, spec, output_level=output_level)
    write(root / 'data.json', dict(version=spec['data_version'], qualification=panel.qualification,
        symbols=spec['symbols'], source_identity=panel.source_identity))
    kinds = spec.get('engines', ['grid', 'signal'])
    if not kinds or len(set(kinds)) != len(kinds) or set(kinds) - {'grid', 'signal'}:
        raise ValueError('Study engines must be unique grid/signal accounts')
    selected = {kind: [] for kind in kinds}
    for fold in folds:
        close = engine.close[spec['regime_asset']]
        classifier = fit_regime_classifier(close.loc[(close.index >= fold.train_start)
            & (close.index < fold.train_end)], RegimeSpecification(**spec['regime']))
        for kind in selected:
            selected[kind].append(select_fold(engine, kind, fold, classifier, spec,
                                              root / kind / fold.fold_id, protocol_id,
                validation_source / kind / fold.fold_id / 'replays'
                if validation_source is not None else None, workers=workers))
    # No held-out account is executed until all fold-local rules have been frozen.
    write(root / 'selection-lock.json', {k: [dict(policy=p, static_scale=s) for p,s in values]
                                        for k,values in selected.items()})
    accounts, diagnostics = {}, {}
    for kind, policies in selected.items():
        accounts[kind], diagnostics[kind] = {}, []
        tasks = []
        for arm in spec['arms']:
            base = policies[0][0].mapping('A')
            schedule = mapping_schedule(policies[0][0].classifier.transform(
                engine.close[spec['regime_asset']]), base)
            for policy, static in policies:
                states = policy.classifier.transform(engine.close[spec['regime_asset']])
                selected_mapping = policy.mapping('A' if arm == 'STATIC' else arm)
                part = mapping_schedule(states, selected_mapping)
                if arm == 'STATIC':
                    part['risk'] = static
                mask = ((part.index >= policy.fold.test_start-pd.Timedelta(hours=1))
                        & (part.index < policy.fold.test_end))
                schedule.loc[mask] = part.loc[mask]
                if arm == 'A':
                    diagnostics[kind].append(dict(fold=policy.fold_id,
                        **regime_diagnostics(states.loc[(states.index >= policy.fold.test_start)
                                                      & (states.index < policy.fold.test_end)])))
            schedule.to_csv(root / kind / f'{arm}-schedule.csv', index_label='bar_open')
            tasks.append((engine, kind, schedule, folds[0].test_start, folds[-1].test_end))
        if workers == 1:
            results = map(_replay_account, tasks)
            for arm, account in zip(spec['arms'], results):
                accounts[kind][arm] = account
                save_account(root / kind / 'test' / arm, account)
                print(f'{kind}/test/{arm} complete', flush=True)
        else:
            from concurrent.futures import ProcessPoolExecutor
            from multiprocessing import get_context
            with ProcessPoolExecutor(max_workers=workers, mp_context=get_context('spawn')) as pool:
                for arm, account in zip(spec['arms'], pool.map(_replay_account, tasks)):
                    accounts[kind][arm] = account
                    save_account(root / kind / 'test' / arm, account)
                    print(f'{kind}/test/{arm} complete', flush=True)
    inference = paired_inference(accounts, spec)
    write(root / 'inference.json', inference)
    write(root / 'states.json', diagnostics)
    performance = dict(seconds=perf_counter()-started,
        peak_working_set_bytes=peak_rss(), workers=workers, output_level=output_level,
        python=__import__('sys').version, numpy=np.__version__, pandas=pd.__version__)
    write(root / 'performance.json', performance)
    summary = dict(status='COMPLETED', protocol=protocol_id, qualification=spec['qualification'],
        metrics={k: {a: v.metrics for a,v in arms.items()} for k,arms in accounts.items()},
        primary=[r for r in inference if r['primary']], performance=performance)
    write(root / 'summary.json', summary)
    write(root / 'status.json', dict(status='COMPLETED', protocol=protocol_id))
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', required=True)
    parser.add_argument('--specification', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--validation-source', help='Reuse completed same-protocol validation replays')
    parser.add_argument('--workers', type=int, choices=(1, 2), default=1)
    parser.add_argument('--output-level', choices=('summary', 'audit'), default='summary')
    args = parser.parse_args()
    run_study(args.data, args.specification, args.output,
              validation_source=args.validation_source, workers=args.workers,
              output_level=args.output_level)


if __name__ == '__main__':
    main()
