import numpy as np
import pandas as pd
import pytest

from factorlab.research.model_drift.rolling import AlertPolicy, DiagnosticHistory
from factorlab.research.model_drift.attribution import ALIGNMENT, attribute
from factorlab.research.model_drift.warning import quality_targets, forecast_contrasts


def observation(day, value, *, cutoff=None, vintage='v1'):
    return dict(date=f'2026-01-{day:02d}', as_of=cutoff or f'2026-01-{day:02d}T21:00:00Z',
                evidence_id=vintage, qualification='HISTORICAL_REUSE_PSEUDO_OOS',
                dimensions=dict(data_quality=False, covariate=value, performance=None))


def test_date_persistence_unknown_recovery_and_restore():
    policy = AlertPolicy(persistence=2, recovery=2)
    history = DiagnosticHistory('reference', policy)
    history.append(observation(1, True))
    assert history.append(observation(1, True))['dimensions']['covariate']['bad_dates'] == 1
    history.append(observation(2, None))
    assert history.append(observation(3, True))['summary'] == 'DRIFT_DETECTED'
    assert history.append(observation(4, None))['dimensions']['covariate']['active']
    history.append(observation(5, False))
    restored = DiagnosticHistory.from_dict(history.to_dict())
    assert restored.append(observation(6, False)) == history.append(observation(6, False))
    assert not restored.result()['dimensions']['covariate']['active']
    assert restored.result()['prospective_observation_days'] == 0


def test_revisions_preserve_issued_asof_results():
    h = DiagnosticHistory('reference', AlertPolicy(persistence=1))
    h.append(observation(1, True))
    issued = h.result(as_of='2026-01-01T22:00:00Z')
    h.append(observation(1, False, cutoff='2026-01-02T21:00:00Z', vintage='v2'))
    assert h.result(as_of='2026-01-01T22:00:00Z') == issued
    assert len(h.to_dict()['observations']) == 2
    with pytest.raises(ValueError, match='Conflicting'):
        h.append(observation(1, True, cutoff='2026-01-02T21:00:00Z', vintage='v3'))


def test_attribution_reconciles_only_aligned_actual_cost_units():
    alignment = {key: key for key in ALIGNMENT}
    signal = dict(alignment=alignment, gross_return=.1)
    account = dict(alignment=alignment, gross_return=.09, net_return=.06,
                   fees=.01, execution_cost=.015, qualification='HISTORICAL_ACCOUNT')
    result = attribute(signal=signal, account=account)['economic']
    assert result['unexplained_residual'] == pytest.approx(.005)
    assert result['signal_to_account_gross_difference'] == pytest.approx(.01)
    account['alignment'] = dict(alignment, currency='OTHER')
    assert attribute(signal=signal, account=account)['economic']['status'] == 'NOT_COMPUTABLE'
    assert attribute()['economic']['qualification'] == 'DATA_LIMITED'


def test_future_target_is_origin_block_and_forecast_is_filtered():
    calendar = pd.bdate_range('2020-01-01', periods=150)
    rng = np.random.default_rng(21)
    quality = pd.Series(rng.normal(size=len(calendar)), index=calendar)
    signal = pd.DataFrame({'drift': rng.normal(size=len(calendar))}, index=calendar)
    target = quality_targets(quality, future_days=5, minimum_days=5)
    assert target.iloc[0] == pytest.approx(quality.iloc[1:6].mean())
    kwargs = dict(future_days=5, recent_days=10, label_lag=2, min_target_days=5, min_train=20)
    first, _ = forecast_contrasts(quality, signal, **kwargs)
    # Outcomes after origin 90 change target realizations, never forecasts at 90.
    perturbed = quality.copy()
    perturbed.iloc[91:] += 1000
    second, _ = forecast_contrasts(perturbed, signal, **kwargs)
    left = first[first.date == calendar[90]].sort_values('baseline')
    right = second[second.date == calendar[90]].sort_values('baseline')
    np.testing.assert_allclose(left.baseline_forecast, right.baseline_forecast)
    np.testing.assert_allclose(left.augmented_forecast, right.augmented_forecast)
    assert not np.allclose(left.target, right.target)


def test_forecast_retains_original_calendar_positions_across_missing_signal():
    calendar = pd.bdate_range('2020-01-01', periods=100)
    quality = pd.Series(np.sin(np.arange(100)), index=calendar)
    signals = pd.DataFrame({'drift': np.cos(np.arange(100))}, index=calendar)
    signals.iloc[60:65] = np.nan
    result, _ = forecast_contrasts(quality, signals, future_days=5, recent_days=5,
        label_lag=2, min_target_days=3, min_train=10)
    selected = result[result.baseline.eq('no_warning')]
    slots = selected.calendar_slot.to_list()
    assert 59 in slots and 65 in slots
    assert not set(range(60, 65)) & set(slots)
    assert (selected.date.to_numpy() == calendar[selected.calendar_slot].to_numpy()).all()


def test_published_target_vintage_must_precede_forecast_fit():
    calendar = pd.bdate_range('2020-01-01', periods=100)
    quality = pd.Series(np.sin(np.arange(100)), index=calendar)
    signals = pd.DataFrame({'drift': np.cos(np.arange(100))}, index=calendar)
    decisions = pd.Series(calendar.tz_localize('UTC'), index=calendar)
    releases = pd.Series(pd.Timestamp('2030-01-01', tz='UTC'), index=calendar)
    result, evidence = forecast_contrasts(quality, signals, future_days=5, recent_days=5,
        label_lag=2, min_target_days=3, min_train=10,
        target_available_at=releases, decision_at=decisions)
    assert result.empty
    assert evidence['qualification'] == 'AS_KNOWN_THEN'
