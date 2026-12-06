"""Known-mechanism synthetic detector experiments, not financial evidence."""
import numpy as np
import pandas as pd

from .distributions import fit_reference, diagnose
from .rolling import AlertPolicy, DiagnosticHistory


SCENARIOS = ('control', 'mean_shift', 'variance_shift', 'tail_shape', 'missingness',
             'correlation', 'universe', 'relationship_reversal', 'execution_cost')


def _features(values, dates, assets):
    return pd.DataFrame(values.reshape(-1, 2),
        index=pd.MultiIndex.from_product([dates, assets], names=['date', 'symbol']), columns=['x', 'z'])


def controlled_study(protocol):
    config = protocol.get('synthetic', protocol)
    seed = config.get('seed', 2104)
    repetitions = config.get('replications', 30)
    train_days, days = config.get('train_days', 80), config.get('observation_days', 80)
    count, change = config.get('assets', 16), config.get('change_day', 20)
    window, step = config.get('window_days', 20), config.get('evaluation_every', 5)
    minimum = config.get('min_samples', 32)
    thresholds = protocol.get('thresholds', {})
    rows = []
    for replication in range(repetitions):
        rng = np.random.default_rng(np.random.SeedSequence([seed, replication]))
        training = rng.normal(size=(train_days, count, 2))
        original = rng.normal(size=(days, count, 2))
        noise = rng.normal(scale=.6, size=(days, count))
        train_dates = pd.bdate_range('2020-01-01', periods=train_days)
        dates = pd.bdate_range(train_dates[-1] + pd.offsets.BDay(), periods=days)
        assets = [f'S{i:03d}' for i in range(count)]
        reference = fit_reference(_features(training, train_dates, assets), feature_id='synthetic-xz',
            data_id=f'seed-{seed}-rep-{replication}', train_start=str(train_dates[0].date()),
            train_end=str(train_dates[-1].date()), min_samples=minimum, bins=10, smoothing=.5)
        for scenario in SCENARIOS:
            values = original.copy()
            label = original[:, :, 0] + noise
            names = list(assets)
            if scenario == 'mean_shift':
                values[change:, :, 0] += 1.5
            elif scenario == 'variance_shift':
                values[change:, :, 0] *= 2.5
            elif scenario == 'tail_shape':
                # Unit-variance heavy tails preserve first two population moments.
                values[change:, :, 0] = rng.standard_t(3, size=(days-change, count)) / np.sqrt(3)
            elif scenario == 'missingness':
                values[change:, :, 0][rng.random((days-change, count)) < .4] = np.nan
            elif scenario == 'correlation':
                values[change:, :, 1] = .9*values[change:, :, 0] + np.sqrt(1-.9**2)*values[change:, :, 1]
            elif scenario == 'relationship_reversal':
                label[change:] = -original[change:, :, 0] + noise[change:]
            score = original[:, :, 0]
            quality = pd.Series([pd.Series(score[i]).rank().corr(pd.Series(label[i]).rank())
                                 for i in range(days)], index=dates)
            history = DiagnosticHistory(reference.reference_id,
                AlertPolicy(window_days=window, min_days=min(window, 10), min_assets=min(count, 10),
                    persistence=thresholds.get('persistence_dates', 3),
                    recovery=thresholds.get('recovery_dates', 3)))
            detections, before, checks = {}, False, []
            for end in range(window-1, days, step):
                current = _features(values[end-window+1:end+1], dates[end-window+1:end+1], names)
                if scenario == 'universe':
                    idx = current.index.to_frame(index=False)
                    switched = idx.date >= dates[change]
                    idx.loc[switched & idx.symbol.isin(assets[:count//2]), 'symbol'] += '_new'
                    current.index = pd.MultiIndex.from_frame(idx)
                report = diagnose(reference, current, expected_assets=assets, min_samples=minimum)
                feature = report['overall']
                psis = [r['psi'] for r in feature.values() if r['psi'] is not None]
                missing = [r['invalid_rate_change'] for r in feature.values()
                           if r['invalid_rate_change'] is not None]
                coverage = report['universe']['daily_coverage']
                data_bad = (bool(missing) and max(missing) > thresholds.get('missing_increase', .1)
                            or any(r['finite_coverage'] < thresholds.get('coverage_floor', .8) for r in coverage))
                correlation = report['correlation']['rms_change']
                covariate = ((bool(psis) and max(psis) > thresholds.get('psi', .2))
                             or (correlation is not None and correlation > .5))
                matured = quality.iloc[max(0, end-window+1):max(0, end-1)]
                performance = bool(len(matured) >= 10 and matured.mean() < 0)
                state = history.append(dict(date=str(dates[end].date()),
                    as_of=dates[end].tz_localize('UTC').isoformat(), evidence_id=f'{scenario}/{end}',
                    qualification='SYNTHETIC_KNOWN_MECHANISM',
                    dimensions=dict(data_quality=bool(data_bad), covariate=bool(covariate),
                                    performance=bool(performance))))
                active = [name for name, value in state['dimensions'].items() if value['active']]
                if end < change:
                    before |= bool(active)
                for name in active:
                    if end >= change and name not in detections:
                        detections[name] = end-change
                # Synthetic cost is a known accounted component, not an inference
                # that prediction scores reveal execution deterioration.
                economic = scenario == 'execution_cost' and end >= change
                if economic:
                    detections.setdefault('known_cost_evidence', end-change)
                checks.append(dict(day=end, state=state['summary'], dimensions=active,
                                   known_cost_increase=economic))
            rows.append(dict(replication=replication, scenario=scenario, false_alert_before_change=before,
                             detections=detections, any_alert=any(c['dimensions'] for c in checks), checks=checks))
    summary = []
    expected = dict(control=None, mean_shift='covariate', variance_shift='covariate',
        tail_shape='covariate', missingness='data_quality', correlation='covariate',
        universe='data_quality', relationship_reversal='performance', execution_cost='known_cost_evidence')
    for scenario in SCENARIOS:
        selected = [r for r in rows if r['scenario'] == scenario]
        dimension = expected[scenario]
        delays = [r['detections'][dimension] for r in selected if dimension in r['detections']]
        summary.append(dict(scenario=scenario, expected_dimension=dimension,
            replications=repetitions, detection_rate=len(delays)/repetitions if dimension else None,
            mean_detection_delay_evaluated_sessions=float(np.mean(delays)) if delays else None,
            right_censored_replications=repetitions-len(delays) if dimension else None,
            prechange_false_alert_rate=float(np.mean([r['false_alert_before_change'] for r in selected])),
            whole_horizon_false_alert_rate=float(np.mean([r['any_alert'] for r in selected])) if scenario=='control' else None))
    return dict(qualification='SYNTHETIC_KNOWN_MECHANISM', seed=seed, summary=summary, runs=rows,
                observation_cadence_sessions=step, persistence_observations=3,
                threshold_source='PREDECLARED_HEURISTIC_NOT_FITTED_TO_EVALUATION_SEEDS',
                limitations=['No input-distribution detector identifies a stable-input relationship reversal',
                             'Execution cost change requires actual aligned cost evidence',
                             'Synthetic mechanisms are not independent prospective financial evidence'])
