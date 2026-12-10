"""Frozen daily factor screening with mature-label walk-forward directions."""
from datetime import datetime, timezone
import json
from pathlib import Path

import numpy as np
import pandas as pd

from factorlab.dataset.identity import json_hash
from factorlab.experiments.tracker import ExperimentTracker
from factorlab.research.automatic import write_json
from factorlab.research.cross_sectional_data import eligibility
from factorlab.research.cross_sectional_factors import factors, forward_labels, transform
from factorlab.research.cross_sectional_statistics import daily_diagnostics, summarize, adjust_family


def paired_ic(scores, labels, minimum):
    """Ranks are recomputed on paired assets, never endpoint survivors alone."""
    x, y = scores.where(labels.notna()), labels.where(scores.notna())
    enough = (x.notna() & y.notna()).sum(axis=1).ge(minimum)
    return pd.DataFrame(dict(ic=x.corrwith(y, axis=1),
        rank_ic=x.rank(axis=1).corrwith(y.rank(axis=1), axis=1))).where(enough, axis=0)


def window_scores(scores, window):
    start, end = map(pd.Timestamp, window)
    return scores.loc[(scores.index >= start) & (scores.index < end)]


def window_labels(labels, window, horizon):
    start, end = map(pd.Timestamp, window)
    result = window_scores(labels, window).copy()
    mature = result.index + pd.Timedelta(days=horizon, hours=1) < end
    return result.where(pd.Series(mature, index=result.index), axis=0)


def run_factor_study(panel, contract, output, *, feature_cache=None):
    """Lock validation choices before each test; retain all tested definitions."""
    if contract['contract_state'] != 'FROZEN_PRE_TEST':
        raise ValueError('formal factor research requires a frozen pre-test contract')
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    write_json(output/'contract.json', contract)
    write_json(output/'consumption.json', dict(started_utc=datetime.now(timezone.utc).isoformat(),
        scope='HISTORICAL_OBSERVED_NOT_FRESH_OOS', stage='FACTOR_RESEARCH',
        input_identity=contract['input_identity'], status='RUNNING'))
    settings, processing = contract['universe'], contract['factor_processing']
    allowed = eligibility(panel, **{key: settings[key] for key in (
        'min_history_hours', 'liquidity_hours', 'min_quote_volume',
        'completeness_fraction', 'max_assets')})
    decision_index = allowed.index[allowed.index.hour == processing['decision_hour_utc']]
    start, end = contract['historical_scope'].split('/')
    decision_index = decision_index[(decision_index >= pd.Timestamp(start)) & (decision_index < pd.Timestamp(end))]
    raw = factors(panel, allowed, contract['factor_definitions'], cache=feature_cache)
    if feature_cache is not None:
        write_json(output/'feature-cache.json', dict(
            dataset_version=feature_cache.dataset_version, context=feature_cache.context,
            statistics=dict(feature_cache.stats), events=feature_cache.events))
    scores = {}
    for name, values in raw.items():
        daily = values.reindex(decision_index)
        for method in processing['transforms']:
            key = name+'-'+method
            scores[key] = transform(daily, allowed.reindex(decision_index), method, processing['winsor_quantile'])
    del raw
    labels = {h: forward_labels(panel, h).reindex(decision_index) for h in processing['horizon_days']}
    folds = walk_forward_dates(pd.Timestamp(start), pd.Timestamp(end), contract['walk_forward'])
    write_json(output/'folds.json', folds)
    feature_root = output/'scores'
    feature_root.mkdir()
    for key, score in scores.items():
        score.to_parquet(feature_root/(key+'.parquet'))
    choices, histories, diagnostics = [], {}, []
    minimum = settings['min_assets']
    for fold in folds:
        validation = []
        directions = {}
        for key, score in scores.items():
            for horizon, label in labels.items():
                identity = key+f'-h{horizon}'
                train_labels = window_labels(label, fold['train'], horizon)
                training = paired_ic(score.reindex(train_labels.index), train_labels, minimum)
                train_mean = training.rank_ic.mean()
                direction = 1 if pd.notna(train_mean) and train_mean > 0 else -1 if pd.notna(train_mean) and train_mean < 0 else 0
                directions[identity] = direction
                validation_labels = window_labels(label, fold['validation'], horizon)
                result = paired_ic(score.reindex(validation_labels.index)*direction, validation_labels, minimum)
                valid = result.rank_ic.dropna()
                accepted = (direction != 0 and len(valid) >= contract['screening']['validation_min_days']
                    and valid.mean() > contract['screening']['validation_directional_rank_ic_min']
                    and valid.gt(0).mean() >= contract['screening']['validation_positive_ic_fraction_min'])
                record = dict(fold=fold['id'], id=identity, score=key, horizon_days=horizon,
                    direction=direction, train_rank_ic=float(train_mean) if pd.notna(train_mean) else None,
                    validation_rank_ic=float(valid.mean()) if len(valid) else None,
                    validation_positive_fraction=float(valid.gt(0).mean()) if len(valid) else None,
                    validation_dates=len(valid), eligible_for_portfolio_screen=bool(accepted))
                validation.append(record)
        ranked = sorted([r for r in validation if r['eligible_for_portfolio_screen']],
                        key=lambda r: (-r['validation_rank_ic'], r['id']))
        selected = []
        # Decorrelation uses validation scores only, not subsequent test prices.
        for candidate in ranked:
            own = window_scores(scores[candidate['score']], fold['validation']).stack()
            redundant = False
            for other in selected:
                comparison = window_scores(scores[other['score']], fold['validation']).stack()
                correlation = own.corr(comparison)
                if pd.notna(correlation) and abs(correlation) >= contract['screening']['max_absolute_pair_correlation']:
                    redundant = True
                    break
            if not redundant:
                selected.append(candidate)
            if len(selected) == contract['screening']['max_factors_per_fold']:
                break
        fold_root = output/fold['id']
        fold_root.mkdir()
        # This receipt is written before accessing this fold's test labels.
        lock = dict(fold=fold, locked_utc=datetime.now(timezone.utc).isoformat(),
                    selection_source='MATURED_TRAIN_AND_VALIDATION_ONLY', factors=selected)
        write_json(fold_root/'validation-lock.json', lock)
        choices.append(lock)
        diagnostics.extend(validation)
        for key, score in scores.items():
            for horizon, label in labels.items():
                identity = key+f'-h{horizon}'
                test_labels = window_labels(label, fold['test'], horizon)
                observed = daily_diagnostics(score.reindex(test_labels.index)*directions[identity],
                    test_labels, min_assets=minimum, groups=processing['groups'])
                observed['fold'] = fold['id']
                observed['direction'] = directions[identity]
                histories.setdefault(identity, []).append(observed)
        print(json.dumps(dict(fold=fold['id'], locked_factors=len(selected))), flush=True)
    pd.DataFrame(diagnostics).to_csv(output/'train-validation-diagnostics.csv', index=False)
    write_json(output/'validation-locks.json', choices)
    rows = []
    daily_root = output/'daily'
    daily_root.mkdir()
    for identity, pieces in histories.items():
        daily = pd.concat(pieces).sort_index()
        horizon = int(identity.rsplit('-h', 1)[1])
        # Restore purge/embargo calendar slots between tests if any exist.
        calendar = pd.date_range(daily.index.min(), daily.index.max(), freq='D')
        planned_dates = len(daily)
        daily = daily.reindex(calendar)
        daily.to_csv(daily_root/(identity+'.csv'), index_label='timestamp')
        for row in summarize(daily, horizon_days=horizon, identity=identity,
                             inference=contract['inference'], signal_dates=planned_dates):
            rows.append(dict(id=identity, horizon_days=horizon, **row))
    family = len(contract['factor_definitions'])*len(processing['transforms'])*len(labels)*3
    summary = adjust_family(rows, family)
    summary.to_csv(output/'summary.csv', index=False)
    tracker = ExperimentTracker(output/'tracker')
    for identity, group in summary.groupby('id', sort=False):
        factor_id = next(spec for spec in contract['factor_definitions'] if identity.startswith(spec['id']+'-'))
        tracker.create_experiment(identity, dict(model='cross_sectional_factor',
            parameters=dict(id=identity, processing=processing),
            factors=[dict(factor_id=factor_id['id'], version='1', definition_hash=json_hash(factor_id))],
            dataset={'historical_input_identity': contract['input_identity']},
            label={'horizon_days': int(group.horizon_days.iloc[0]), 'execution': 'NEXT_OPEN_TO_HORIZON_OPEN'},
            windows={key: None for key in ('train', 'validation', 'test')},
            walk_forward={'folds': folds, 'settings': contract['walk_forward']}, costs=None))
        prediction_metrics = {}
        for row in group.itertuples():
            for metric in ('mean', 'hac_p_value', 'holm_p_value'):
                value = getattr(row, metric)
                prediction_metrics[row.metric+'_'+metric] = float(value) if pd.notna(value) else None
        tracker.append_run(identity, identity, status='SUCCEEDED', test_status='SUCCEEDED',
            qualification='SYNTHETIC' if contract['input_identity'].get('synthetic') else 'REAL_CANDIDATE',
            code={'commit': None, 'tree': None},
            environment={'device': 'cpu', 'frozen_source_identity': contract.get('source_identity')},
            command=['run_cross_sectional_factor_research', '--stage', 'factors'],
            validation={'oos_eligibility': 'HISTORICAL_OBSERVED_NOT_FRESH_OOS', 'family_size': family},
            prediction_metrics=prediction_metrics, portfolio_metrics={},
            artifacts={'daily': {'path': str((daily_root/(identity+'.csv')).resolve())}},
            timestamp=datetime.now(timezone.utc).isoformat())
    correlations = pd.DataFrame({key: value.stack() for key, value in scores.items()}).corr()
    correlations.to_csv(output/'factor-score-correlation.csv')
    write_json(output/'consumption-completed.json', dict(completed_utc=datetime.now(timezone.utc).isoformat(),
        scope='HISTORICAL_OBSERVED_NOT_FRESH_OOS', status='COMPLETED', folds=len(folds),
        primary_comparison_family=family, factor_ids=list(scores),
        candidate_portfolio_selection_source='VALIDATION_LOCKS_NOT_TEST_SUMMARY'))
    return summary


def walk_forward_dates(start, end, settings):
    """UTC half-open folds with disjoint scored tests and explicit empty gaps."""
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    day = pd.Timedelta(days=1)
    train_end = start + settings['initial_train_days'] * day
    folds = []
    while True:
        validation_start = train_end + settings['purge_days'] * day
        validation_end = validation_start + settings['validation_days'] * day
        test_start = validation_end + settings['embargo_days'] * day
        test_end = test_start + settings['test_days'] * day
        if test_end > end:
            break
        folds.append(dict(id=f'fold-{len(folds)+1:02d}',
            train=[start.isoformat(), train_end.isoformat()],
            validation=[validation_start.isoformat(), validation_end.isoformat()],
            test=[test_start.isoformat(), test_end.isoformat()]))
        train_end += settings['step_days'] * day
    return folds
