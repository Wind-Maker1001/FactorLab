"""Portable research dispatch over frozen input evidence."""
from dataclasses import asdict, is_dataclass
import json
import math

import numpy as np
import pandas as pd

from factorlab.dataset.identity import json_hash
from .attribution import attribute
from .rolling import AlertPolicy, DiagnosticHistory, instant


def portable(value):
    if is_dataclass(value):
        return portable(asdict(value))
    if isinstance(value, dict):
        return {str(k): portable(v) for k, v in value.items()}
    if isinstance(value, (tuple, list, np.ndarray)):
        return [portable(v) for v in value]
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        return float(value) if math.isfinite(value) else None
    if isinstance(value, (pd.Timestamp,)):
        return value.isoformat()
    return value


def panel(records):
    frame = pd.DataFrame(records)
    if frame.empty:
        raise ValueError('Explicit feature observations required')
    frame['date'] = pd.to_datetime(frame.date)
    return frame.set_index(['date', 'symbol']).sort_index()


def run_study(definition, data):
    """Inputs are closed JSON evidence, not paths to executable model objects."""
    if definition['schema_version'] != 1 or data['schema_version'] != 1:
        raise ValueError('Unsupported diagnostic schema')
    cutoff = instant(definition['as_of'])
    mode = definition['mode']
    if mode == 'controlled':
        from .controlled import controlled_study
        study = controlled_study(definition['protocol'])
    elif mode == 'warning':
        from .warning import forecast_contrasts, infer_contrasts
        rows = pd.DataFrame(data['observations'])
        rows['date'] = pd.to_datetime(rows.date)
        rows = rows.loc[rows.date.dt.date <= cutoff.date()].copy()
        releases = rows.available_at.map(lambda value: instant(value) if value is not None else pd.NaT)
        rows.loc[releases.isna() | (releases > cutoff), 'rank_ic'] = np.nan
        rows = rows.set_index('date').sort_index()
        protocol = definition['protocol']
        contrasts, evidence = forecast_contrasts(rows.rank_ic, rows[protocol['signals']],
            future_days=protocol['future_quality_days'], recent_days=protocol['recent_quality_days'],
            label_lag=protocol.get('historical_availability_lag_sessions', protocol['label_holding_days']),
            min_target_days=protocol['minimum_valid_target_days'],
            min_train=protocol['minimum_training_origins'], calendar_days=protocol['fixed_calendar_days'])
        contrasts['model'] = data['model']
        candidates = [dict(model=data['model'], signal=s, baseline=b)
                      for s in protocol['signals'] for b in protocol['baselines']]
        study = dict(evidence=evidence, contrasts=contrasts.to_dict('records'),
                     inference=infer_contrasts(contrasts, candidates, options=protocol['inference'],
                                                family_size=protocol['confirmatory_family_size']))
    elif mode == 'diagnostic':
        from .distributions import fit_reference, diagnose
        train = panel(data['training'])
        identity = definition['model_identity']
        if (set(identity) != {'model_id', 'version', 'artifact_id', 'preprocessor_id'}
                or any(not isinstance(v, str) or not v for v in identity.values())):
            raise ValueError('Frozen model/version/artifact/preprocessor identity required')
        observations = pd.DataFrame(data['observations'])
        available = observations.available_at.map(lambda value: instant(value) if value is not None else pd.NaT)
        observations = observations.loc[available.notna() & (available <= cutoff)].drop(columns='available_at')
        protocol = definition['protocol']
        reference = fit_reference(train, feature_id=definition['feature_id'], data_id=definition['data_id'],
            train_start=definition['train_start'], train_end=definition['train_end'],
            min_samples=protocol.get('min_samples', 32), bins=protocol.get('bins', 10),
            smoothing=protocol.get('smoothing', .5))
        history_scope = json_hash(dict(reference_id=reference.reference_id, model_identity=identity,
            member_identities=definition.get('member_identities'),
            label_identity=definition.get('label_identity'), qualification=definition['qualification'],
            clock=protocol.get('clock', 'ACTUAL')))
        history = (DiagnosticHistory.from_dict(data['history']) if 'history' in data else
                   DiagnosticHistory(history_scope, AlertPolicy(**protocol.get('alerts', {}))))
        if history.policy != AlertPolicy(**protocol.get('alerts', {})):
            raise ValueError('Changing alert policy requires a separate diagnostic history')
        if history.reference_id != history_scope:
            raise ValueError('Diagnostic history and frozen reference differ')
        for observation in data.get('alert_observations', []):
            if instant(observation['as_of']) > cutoff:
                raise ValueError('Alert observation follows diagnostic cutoff')
            history.append(observation)
        if observations.empty:
            return portable(dict(schema='FACTORLAB_MODEL_DRIFT_STUDY_V1', qualification=definition['qualification'],
                protocol_identity=json_hash(definition), input_identity=json_hash(data),
                as_of=cutoff.isoformat(), mode=mode, automatic_actions=False,
                prospective_observation_days_added=0, study=dict(status='INSUFFICIENT_DATA',
                    history=history.to_dict(), state=history.result(as_of=cutoff),
                    reason='No feature observations available by cutoff')))
        current = panel(observations.to_dict('records'))
        if current.index.get_level_values('date').max().date() > cutoff.date():
            raise ValueError('Available feature observation has a future session date')
        dates = current.index.get_level_values('date').unique().sort_values()
        calendar = pd.DatetimeIndex(pd.to_datetime(definition.get('observation_calendar', dates)))
        if not calendar.is_unique or not calendar.is_monotonic_increasing or calendar.tz is not None:
            raise ValueError('Unique ordered observation session calendar required')
        if not set(dates).issubset(set(calendar)):
            raise ValueError('Feature sessions outside observation calendar')
        calendar = calendar[calendar.date <= cutoff.date()][-protocol.get('window_days', 60):]
        current = current.loc[current.index.get_level_values('date').isin(calendar)]
        if len(calendar) and calendar.min() <= pd.Timestamp(definition['train_end']):
            raise ValueError('Diagnostic observation window overlaps training reference')
        drift = diagnose(reference, current, expected_assets=definition['expected_assets'],
                         min_samples=protocol.get('min_samples', 32))
        coverage = drift['universe']['daily_coverage']
        observed_dates = {row['date'] for row in coverage}
        for date in calendar:
            if str(date.date()) not in observed_dates:
                coverage.append(dict(date=str(date.date()), observed_assets=0, finite_assets=0,
                    expected_assets=len(definition['expected_assets']), observed_coverage=0.0, finite_coverage=0.0))
        coverage.sort(key=lambda row: row['date'])
        study = dict(reference=reference.to_dict(), drift=drift, history=history.to_dict(),
                     state=history.result(as_of=cutoff),
                     attribution=attribute(**data.get('economic_evidence', {})))
        if 'predictions' in data:
            label_identity = definition['label_identity']
            if (not label_identity.get('label_id') or label_identity.get('horizon_days') != protocol.get('horizon_days', 2)):
                raise ValueError('Matching label identity and horizon contract required')
            from factorlab.models.receipts import PredictionReceipt, PredictionProvenance
            from .predictions import evaluate_predictions, ensemble_diagnostics
            receipts = {}
            for name, payload in data['predictions'].items():
                receipt = PredictionReceipt(PredictionProvenance(**payload['provenance']),
                    pd.DataFrame(payload['predictions']), source_ids=payload.get('source_ids', []))
                if receipt.receipt_id != payload['receipt_id']:
                    raise ValueError('Prediction identity mismatch')
                declared = definition.get('member_identities', {}).get(name, identity)
                provenance = receipt.provenance
                if (any(getattr(provenance, field) != declared[field]
                        for field in ('model_id', 'artifact_id', 'preprocessor_id'))
                        or provenance.feature_id != definition['feature_id']
                        or provenance.training_data_id != definition['data_id']):
                    raise ValueError('Prediction provenance differs from frozen diagnostic identity')
                receipts[name] = receipt
            study['prediction_quality'] = {name: evaluate_predictions(receipt, pd.DataFrame(data['labels']),
                as_of=cutoff, expected_assets=definition['expected_assets'],
                window_days=protocol.get('window_days', 60), min_assets=protocol.get('min_assets', 10),
                clock=protocol.get('clock', 'ACTUAL'), horizon_days=protocol.get('horizon_days', 2),
                target_semantics=protocol.get('target_semantics'), calendar=calendar) for name, receipt in receipts.items()}
            study['ensemble'] = ensemble_diagnostics(receipts, as_of=cutoff,
                expected_assets=definition['expected_assets'], clock=protocol.get('clock', 'ACTUAL'),
                weights=protocol.get('weights'), calendar=calendar)
        policy = history.policy
        coverage = drift['universe']['daily_coverage']
        enough_dates = len(coverage) >= policy.min_days
        sufficient = enough_dates and all(r['observed_assets'] >= policy.min_assets for r in coverage)
        psis = [r['psi'] for r in drift['overall'].values() if r['psi'] is not None]
        invalid = [r['invalid_rate_change'] for r in drift['overall'].values()
                   if r['invalid_rate_change'] is not None]
        quality_issue = (any(r['finite_coverage'] < policy.coverage_floor for r in coverage)
                         or any(v > policy.missing_increase for v in invalid)) if enough_dates else None
        covariate = any(v > policy.psi_threshold for v in psis) if sufficient and psis else None
        quality_windows = [[row['rank_ic'] for row in v['daily'][-policy.window_days:]
                            if row['rank_ic'] is not None]
                           for v in study.get('prediction_quality', {}).values()]
        quality_values = [sum(values) / len(values) for values in quality_windows
                          if len(values) >= policy.min_days]
        performance = any(v < policy.rank_ic_floor for v in quality_values) if quality_values else None
        history.append(dict(date=str(calendar.max().date()),
            as_of=cutoff.isoformat(), evidence_id=json_hash(portable(dict(drift=drift,
                prediction_quality=study.get('prediction_quality'), ensemble=study.get('ensemble'),
                attribution=study['attribution']))), qualification=definition['qualification'],
            dimensions=dict(data_quality=quality_issue, covariate=covariate, performance=performance)))
        study['history'], study['state'] = history.to_dict(), history.result(as_of=cutoff)
    else:
        raise ValueError('Unknown model drift study mode')
    result = dict(schema='FACTORLAB_MODEL_DRIFT_STUDY_V1', qualification=definition['qualification'],
        protocol_identity=json_hash(definition), input_identity=json_hash(data),
        as_of=cutoff.isoformat(), mode=mode, automatic_actions=False,
        prospective_observation_days_added=0, study=study)
    return portable(result)
