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
    import importlib.util
    import json
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location('p14_runner', root/'tools/research/run_alpha_discovery.py')
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    panel = synthetic_panel(hours=24*150+1, assets=20)
    index = next(iter(panel.bars.values())).index
    eligible = pd.DataFrame(True, index=index, columns=sorted(panel.bars))
    scores, volatility, beta, breadth = mechanism_scores(panel, eligible)
    scores = {key: value.rank(axis=1, pct=True) for key, value in scores.items()}
    config = json.loads((root/'configs/research/p14_04_alpha_discovery.json').read_text())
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
