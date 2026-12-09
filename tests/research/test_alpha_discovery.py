"""Causality and cash-flow counterexamples for the new research hypotheses."""
import numpy as np
import pandas as pd
import pytest

from factorlab.research.alpha_discovery import frictional_screen, mechanism_scores, signed_targets
from factorlab.research.cross_sectional_data import ResearchPanel


def synthetic_panel(hours=2200, assets=12):
    rng = np.random.default_rng(1404)
    index = pd.date_range('2023-01-01', periods=hours, freq='h', tz='UTC')
    bars, funding = {}, {}
    common = rng.normal(0, .002, hours)
    for i in range(assets):
        close = 100*np.exp(np.cumsum(common+rng.normal(0, .003, hours)))
        amount = rng.lognormal(16, .4, hours)
        bars[str(i)] = pd.DataFrame(dict(open=close, high=close*1.01, low=close*.99, close=close,
            volume=amount/close, quote_volume=amount), index=index)
        times = index[::8]
        funding[str(i)] = pd.DataFrame(dict(timestamp=times,
            rate=rng.normal(0, .0001, len(times)), mark=close[::8]))
    return ResearchPanel(bars, funding, {}, [])


def test_future_observations_cannot_change_past_scores():
    panel = synthetic_panel()
    index = next(iter(panel.bars.values())).index
    eligible = pd.DataFrame(True, index=index, columns=sorted(panel.bars))
    before, _, _, _ = mechanism_scores(panel, eligible)
    boundary = index[1800]
    for frame in panel.bars.values():
        frame.loc[frame.index > boundary, 'close'] *= 3
        frame.loc[frame.index > boundary, 'quote_volume'] *= 20
    for events in panel.funding.values():
        events.loc[events.timestamp >= boundary+pd.Timedelta(hours=1), 'rate'] = .5
    after, _, _, _ = mechanism_scores(panel, eligible)
    for key in before:
        pd.testing.assert_frame_equal(before[key].loc[:boundary], after[key].loc[:boundary])
    assert before['residual_continuation'].loc[boundary].notna().all()


def test_settlement_at_next_open_is_not_a_signal_input():
    panel = synthetic_panel()
    index = next(iter(panel.bars.values())).index
    eligible = pd.DataFrame(True, index=index, columns=sorted(panel.bars))
    before, _, _, _ = mechanism_scores(panel, eligible)
    settlement = panel.funding['0'].timestamp.iloc[-1]
    panel.funding['0'].loc[panel.funding['0'].timestamp.eq(settlement), 'rate'] = 100.
    after, _, _, _ = mechanism_scores(panel, eligible)
    for key in ('crowding_failed_trend', 'funding_momentum_168'):
        pd.testing.assert_frame_equal(before[key].loc[:settlement-pd.Timedelta(hours=1)],
                                      after[key].loc[:settlement-pd.Timedelta(hours=1)])


def test_flat_conditional_scores_do_not_open_arbitrary_tied_assets():
    times = pd.date_range('2024-01-01 23:00', periods=8, freq='D', tz='UTC')
    scores = pd.DataFrame(0., index=times, columns=list('abcdefghij'))
    settings = dict(minimum_distinct_scores=3, method='notional_neutral', k=3,
                    gross=.8, rebalance_days=3)
    weights = signed_targets(scores, scores+1, scores+1, settings)
    assert weights.eq(0).all().all()


def test_screen_pays_opening_funding_before_exiting_and_terminal_costs():
    times = pd.date_range('2024-01-01', periods=49, freq='h', tz='UTC')
    bars = {'A': pd.DataFrame(dict(open=100., close=100.), index=times)}
    events = pd.DataFrame(dict(timestamp=pd.to_datetime(['2024-01-01', '2024-01-02'], utc=True),
                               rate=[.1, .1], mark=[100., 100.]))
    panel = ResearchPanel(bars, {'A': events}, {}, [])
    decisions = pd.to_datetime(['2023-12-31 23:00', '2024-01-01 23:00'], utc=True)
    targets = pd.DataFrame({'A': [.5, 0.]}, index=decisions)
    daily, _ = frictional_screen(targets, panel, times[0], times[-1], fee_rate=.001, slippage_bps=0)
    assert daily.iloc[0].funding_return == 0
    # Day-one entry fee reduces wealth; inherited position notional stays 0.5.
    assert daily.iloc[1].funding_return == pytest.approx(-.05/.9995)
    assert daily.iloc[1].trading_cost == pytest.approx(.0005/.9995)
    assert daily.iloc[-1].nav == pytest.approx(.949)


def test_fixed_window_pipeline_produces_net_cost_and_corrected_inference(tmp_path):
    from factorlab.research import alpha_discovery as runner
    panel = synthetic_panel(hours=24*150+1, assets=20)
    index = next(iter(panel.bars.values())).index
    eligible = pd.DataFrame(True, index=index, columns=sorted(panel.bars))
    scores, volatility, beta, breadth = mechanism_scores(panel, eligible)
    scores = {key: value.rank(axis=1, pct=True) for key, value in scores.items()}
    config = {'portfolio': {'method': 'notional_neutral', 'k': 5, 'gross': 0.8, 'rebalance_days': 3, 'capital_usdt': 10000, 'minimum_distinct_scores': 3, 'all_zero_score_action': 'CASH', 'reserve_trigger': 0.1, 'reserve_restore': 0.2}, 'cost_cases': [{'id': 'base', 'fee_multiplier': 1, 'slippage_multiplier': 1, 'capacity_multiplier': 1, 'fill_ratio': 1, 'delay_bars': 0}, {'id': 'double_cost', 'fee_multiplier': 2, 'slippage_multiplier': 2, 'capacity_multiplier': 1, 'fill_ratio': 1, 'delay_bars': 0}, {'id': 'execution_stress', 'fee_multiplier': 2, 'slippage_multiplier': 2, 'capacity_multiplier': 0.5, 'fill_ratio': 0.5, 'delay_bars': 1}], 'inference': {'confidence_level': 0.95, 'hac_lags': 20, 'bootstrap_block_days': 20, 'bootstrap_repetitions': 2000, 'min_valid_days': 60, 'min_coverage': 0.8, 'random_seed': 1404}, 'mechanisms': [{'id': 'residual_continuation', 'control': 'skip_momentum_168'}, {'id': 'crowding_failed_trend', 'control': 'negative_funding_sum_168'}, {'id': 'isolated_liquidity_reversal', 'control': 'residual_reversal_24'}], 'primary_family': {'candidates': 3, 'metrics': ['ic', 'rank_ic', 'top_bottom', 'net_excess_over_mechanism_control'], 'size_per_selection_window': 12, 'direction': 'PREDECLARED_POSITIVE_NO_SIGN_FLIPS', 'controls_are_not_selectable_candidates': True}, 'execution': {'fee_rate': 0.0005, 'slippage_bps': 3, 'participation': 0.01, 'signal': 'AFTER_COMPLETED_HOURLY_BAR_NEXT_OPEN', 'rules': 'CONDITIONAL_CURRENT_RULES_NOT_HISTORICALLY_CERTIFIED', 'funding': 'OBSERVED_SETTLEMENTS_AND_MARKS_NO_IMPUTATION'}, 'horizon_days': 3, 'decision_hour_utc': 23, 'minimum_assets': 15, 'groups': 5, 'study': 'synthetic-alpha', 'windows': {}}
    config['inference']['bootstrap_repetitions'] = 100
    config['windows']['validation'] = [index[24*75].isoformat(), index[24*145].isoformat()]
    decisions = index[index.hour == 23]
    targets = {key: signed_targets(value.loc[decisions], volatility.loc[decisions],
        beta.loc[decisions], config['portfolio']) for key, value in scores.items()}
    targets['CASH'] = next(iter(targets.values()))*0
    inference, summary, _ = runner.evaluate_window(tmp_path, 'validation', config, panel, scores, targets, breadth)
    candidate = summary.loc[summary.candidate.eq('residual_continuation')].set_index('case')
    assert candidate.loc['base', 'cost_fraction_sum'] > 0
    assert candidate.loc['double_cost', 'net_return'] < candidate.loc['base', 'net_return']
    primary = inference.loc[inference.candidate.isin([m['id'] for m in config['mechanisms']])]
    assert len(primary) == 12
    finite = primary.hac_p_value.notna()
    assert (primary.loc[finite, 'holm_p_value'] >= primary.loc[finite, 'hac_p_value']).all()


def test_screen_rejects_missing_held_price_instead_of_imputing_return():
    panel = synthetic_panel(hours=49, assets=1)
    index = panel.bars['0'].index
    panel.bars['0'].loc[index[24], 'open'] = np.nan
    targets = pd.DataFrame({'0': [.5]}, index=[index[0]-pd.Timedelta(hours=1)])
    with pytest.raises(ValueError, match='positive observed open'):
        frictional_screen(targets, panel, index[0], index[-1], fee_rate=0, slippage_bps=0)
