"""Financial counterexamples for selection boundaries and calendar inference."""
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from factorlab.metrics.robustness import RobustnessOptions, block_starts, mean_uncertainty
from factorlab.research import alpha_discovery as alpha_workflow, multi_mechanism_overlay
from factorlab.research.champion import SelectionPolicy, paired_evidence
from factorlab.metrics.risk import crypto_daily_performance as performance
from factorlab.research.cross_sectional_statistics import summarize
from factorlab.research.cross_sectional_study import window_scores


@pytest.mark.parametrize('returns,expected', [
    ([-.5] + [0.] * 99, -.1),
    ([-.5, -.2, -.2] + [0.] * 47, -.32),
    ([-.5, -.1] + [0.] * 28, -11/30),
])
def test_empirical_es_fractional_mass_and_signed_loss_contract(returns, expected):
    signed = performance(returns)
    loss = alpha_workflow.metrics(returns)
    assert signed['cvar_95'] == pytest.approx(expected)
    assert loss['cvar_95_loss'] == pytest.approx(-expected)
    assert signed['var_95'] == pytest.approx(-loss['var_95_loss'])


def test_future_execution_marks_do_not_change_source_admitted_targets(monkeypatch):
    dates = pd.date_range('2020-01-01', periods=6, tz='UTC')
    allowed = pd.DataFrame(True, index=dates, columns=['BTC', 'ETH'])
    score = allowed.astype(float).mul([1., 2.], axis=1)
    future = {'bad': False}
    monkeypatch.setattr(alpha_workflow, 'eligibility', lambda *a, **k: allowed)
    monkeypatch.setattr(alpha_workflow, 'prepare_execution_panel', lambda *a: (
        None, None, None, [dict(symbol=s, status=(
            'MISSING_SETTLEMENT_MARK' if future['bad'] and s == 'ETH'
            else 'CONDITIONAL_EXECUTABLE')) for s in allowed.columns]))
    monkeypatch.setattr(alpha_workflow, 'mechanism_scores', lambda *a: (
        {'alpha': score}, score * 0 + 1., score * 0 + 1., score.mean(axis=1)))
    monkeypatch.setattr(alpha_workflow, 'signed_targets', lambda s, *a: s.div(s.sum(axis=1), axis=0))
    config = dict(universe={}, data_range=[dates[0], dates[-1]], decision_hour_utc=0,
                  minimum_assets=2, portfolio=dict(gross=1., rebalance_days=1))
    before = alpha_workflow.make_targets(SimpleNamespace(), config)
    future['bad'] = True
    after = alpha_workflow.make_targets(SimpleNamespace(), config)
    assert before[3] != after[3]
    for key in before[1]:
        pd.testing.assert_frame_equal(before[1][key], after[1][key])
    assert after[1]['alpha'].loc[dates[0], 'ETH'] > 0


def test_validation_decorrelation_excludes_right_endpoint():
    dates = pd.date_range('2020-01-01', periods=4)
    own = pd.DataFrame({'BTC': [1., 2., 3., 1e8]}, index=dates)
    other = pd.DataFrame({'BTC': [1., 2., 3., -1e8]}, index=dates)
    window = [dates[0], dates[-1]]
    correlation = window_scores(own, window).stack().corr(window_scores(other, window).stack())
    other.loc[dates[-1]] = 1e8
    assert correlation == pytest.approx(1.)
    assert window_scores(own, window).stack().corr(window_scores(other, window).stack()) == correlation


def test_gap_slots_do_not_inflate_planned_signal_coverage():
    daily = pd.DataFrame({name: [1., 2., np.nan, np.nan, 3., np.nan]
        for name in ('ic', 'rank_ic', 'top_bottom', 'signal_assets', 'coverage',
                     'monotonicity', 'turnover')})
    inference = dict(hac_lags=1, bootstrap_block_days=2, bootstrap_repetitions=100,
                     min_valid_days=4, min_coverage=.8)
    evidence = summarize(daily, horizon_days=1, identity='gapped', inference=inference,
                         signal_dates=4)[0]
    assert evidence['coverage'] == .75
    assert evidence['calendar_slots'] == 6
    assert evidence['missing_metric_dates'] == 1


def test_fold_boundaries_change_hac_and_forbid_cross_fold_blocks():
    values = np.array([-.03, -.02, -.01, 0., .01, .02, .03, .04])
    segments = np.repeat(['fold-a', 'fold-b'], 4)
    options = RobustnessOptions(hac_lags=2, bootstrap_block_days=3,
        bootstrap_repetitions=100, min_valid_days=6, holding_days=1)
    joined = mean_uncertainty(values, signal_dates=8, options=options)
    split = mean_uncertainty(values, signal_dates=8, options=options, segments=segments)
    assert split['mean'] == joined['mean']
    assert split['hac_standard_error'] != joined['hac_standard_error']
    np.testing.assert_array_equal(block_starts(8, 3, segments), [0, 1, 4, 5])
    policy = SelectionPolicy(block_days=3, min_oos_days=6, resamples=100)
    dates = pd.bdate_range('2020-01-01', periods=8)
    left = pd.DataFrame(dict(date=dates, strategy_return=values, fold=segments))
    right = left.assign(strategy_return=0.)
    paired = paired_evidence(left, right, policy, 1)
    assert paired['calendar_slots'] == 8  # Weekends are not exchange slots.
    assert paired['hac_standard_error'] == pytest.approx(split['hac_standard_error'])
    left.loc[4:, 'date'] += pd.Timedelta(days=90)
    right['date'] = left.date
    assert paired_evidence(left, right, policy, 1)['hac_standard_error'] == paired['hac_standard_error']


@pytest.mark.parametrize('reverse', [False, True])
def test_positive_blocks_restart_alignment_at_each_fold(reverse):
    values = np.array([.02] * 4 + [-.01] * 4)
    if reverse:
        values = values[::-1]
    left = pd.DataFrame(dict(date=pd.bdate_range('2020-01-01', periods=8),
                             strategy_return=values, fold=[0] * 4 + [1] * 4))
    right = left.assign(strategy_return=0.)
    policy = SelectionPolicy(block_days=3, min_oos_days=6, resamples=100)
    result = paired_evidence(left, right, policy, 1)
    assert result['positive_block_fraction'] == .5


def test_zero_weight_missing_covariance_is_not_active_missing_covariance(monkeypatch):
    dates = pd.date_range('2020-01-01', periods=8, freq='h')
    close = pd.DataFrame(dict(BTC=[100., 102., 101., 104., 103., 106., 104., 108.],
                              ETH=np.nan), index=dates)
    rates = close * 0
    base = pd.DataFrame(dict(BTC=.5, ETH=0.), index=dates)
    monkeypatch.setattr(multi_mechanism_overlay, 'target_weights', lambda *a, **k: base)
    specification = dict(additional_volatility_ceiling=.1,
        market_state=dict(positive_multiplier=1., nonpositive_multiplier=.5),
        funding=dict(nonpositive_multiplier=1., positive_multiplier=.5,
                     missing_active_rate_multiplier=0.))
    _, scalars, signals = multi_mechanism_overlay.scalar_targets(close, rates, {'long_hours': 3}, specification)
    assert np.isfinite(signals.annual_base_vol.iloc[-1])
    assert scalars.B.iloc[-1] > 0
    base['ETH'] = .1
    _, active, signals = multi_mechanism_overlay.scalar_targets(close, rates, {'long_hours': 3}, specification)
    assert pd.isna(signals.annual_base_vol.iloc[-1])
    assert active.B.iloc[-1] == 0.
