"""Financial execution contracts exercised through native replay adapters."""
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

from factorlab.experiments.grid_paper import deterministic_bars
from factorlab.research.strategy_stress.adapters import FundingCarryReplayAdapter, GridReplayAdapter
from factorlab.research.strategy_stress.scenarios import Scenario, StressComponent, transform_ohlcv
from factorlab.strategies.grid import GridConfig
from factorlab.strategies.grid_execution import GridRules


def carry(bars=None, *, weight=.5, funding=None, execution=None):
    index = pd.date_range('2024-01-01', periods=7, freq='D', tz='UTC')
    if bars is None:
        bars = {'A': pd.DataFrame(dict(open=100., high=100., low=100., close=100., volume=10000.), index=index)}
    weights = pd.DataFrame({'A': [weight]}, index=index[:1])
    rules = {'A': dict(stepSize='.01', minQty='.01', minNotional='1', tickSize='.01')}
    adapter = FundingCarryReplayAdapter(bars, weights, funding or {}, rules,
        start=index[0], end=index[-1], estimand='fixed_intent',
        execution=dict(fee_rate=0, slippage_bps=0, participation=1,
                       liquidate_terminal=False, **(execution or {})))
    return index, bars, adapter


def test_delayed_native_orders_and_fills_do_not_see_future_bars():
    index, bars, adapter = carry()
    scenario = Scenario(components=(StressComponent('delay', 1, 'bars'),))
    before = adapter.replay(scenario)
    changed = {'A': bars['A'].copy()}
    changed['A'].loc[index[4]:, ['open', 'high', 'low', 'close']] = 175.
    changed['A'].loc[index[4]:, 'volume'] = 2.
    _, _, perturbed = carry(changed)
    after = perturbed.replay(scenario)
    assert before.fills.timestamp.iloc[0] == index[2]
    assert not (before.fills.timestamp < index[2]).any()
    pd.testing.assert_frame_equal(before.fills.loc[before.fills.timestamp < index[4]],
                                  after.fills.loc[after.fills.timestamp < index[4]])
    assert before.native['orders'] == after.native['orders']
    assert len(before.native['orders']) == 1


def test_native_partial_fill_uses_previous_volume_not_execution_bar_volume():
    index, bars, _ = carry()
    bars['A']['volume'] = [12.34, 999999., 10000., 10000., 10000., 10000., 10000.]
    _, _, adapter = carry(bars)
    scenario = Scenario(components=(StressComponent('capacity', .1, 'fraction'),
                                    StressComponent('fill', .5, 'fraction')))
    result = adapter.replay(scenario)
    assert len(result.fills) == 1
    fill = result.fills.iloc[0]
    assert fill.timestamp == index[1]
    assert fill.quantity == pytest.approx(.61)
    assert fill.quantity <= bars['A'].volume.iloc[0] * .1 * .5
    changed = {'A': bars['A'].copy()}
    changed['A'].loc[index[1], 'volume'] = 1.
    _, _, other = carry(changed)
    pd.testing.assert_frame_equal(result.fills, other.replay(scenario).fills)


@pytest.mark.parametrize('weight,rate,expected', [(.5, .01, -50.), (-.5, .01, 50.),
                                                   (.5, -.01, 50.), (-.5, -.01, -50.)])
def test_native_signed_funding_conserves_cash_and_equity(weight, rate, expected):
    index, _, _ = carry()
    funding = {'A': pd.DataFrame(dict(timestamp=[index[2]], rate=[rate], mark=[100.]))}
    _, _, adapter = carry(weight=weight, funding=funding, execution={'allow_short': True})
    result = adapter.replay()
    assert result.diagnostics['funding'] == pytest.approx(expected)
    assert result.daily.cash.iloc[-1] == pytest.approx(10000. + expected)
    assert result.daily.equity.iloc[-1] == pytest.approx(10000. + expected)
    assert result.fills.quantity.iloc[0] == 50.
    assert result.fills.side.iloc[0] == ('BUY' if weight > 0 else 'SELL')


def test_funding_window_uses_bar_times_and_reversal_preserves_signed_cashflow():
    index, _, _ = carry()
    events = {'A': pd.DataFrame(dict(timestamp=[index[2], index[4]], rate=[.01,.01], mark=[100.,100.]))}
    _, _, adapter = carry(funding=events)
    result = adapter.replay(Scenario((StressComponent('funding', -1, 'multiplier', start=3, stop=5),)))
    assert result.diagnostics['funding'] == pytest.approx(0.)


def test_intent_factory_receives_actual_scenario_and_path_identity():
    index, bars, _ = carry()
    seen = []
    def factory(changed, funding, parameters, *, scenario, path_id):
        seen.append((scenario.seed, path_id))
        return pd.DataFrame({'A':[.5]}, index=index[:1])
    adapter = FundingCarryReplayAdapter(bars, None, {},
        {'A':dict(stepSize='.01', minQty='.01', minNotional='1', tickSize='.01')},
        start=index[0], end=index[-1], intent_factory=factory)
    adapter.replay(Scenario(seed=73), path_id=9)
    assert seen == [(73,9)]


def test_fractional_decimal_grid_multiplier_reaches_native_broker():
    config = GridConfig(lower=80, upper=120, levels=4, initial_inventory=0,
                        quantity=2, fee_bps=0, slippage_bps=0, max_drawdown=1,
                        breakout='pause')
    rules = GridRules(Decimal(1), Decimal('.1'), Decimal('.1'), Decimal('.1'), Decimal(1))
    adapter = GridReplayAdapter(deterministic_bars(), config, rules,
        execution=dict(capital=Decimal('10000'), fee_rate=Decimal('.001'),
                       slippage=Decimal('0'), participation=Decimal('1')))
    result = adapter.replay(Scenario(components=(StressComponent('fees', 1.5, 'multiplier'),)))
    native, _ = result.native
    assert Decimal(native['execution']['fee_rate']) == Decimal('.0015')
    assert not result.fills.empty
    assert result.fills.fee.astype(float).sum() == pytest.approx(
        result.fills.notional.astype(float).sum() * .0015, abs=1e-7)


def test_news_joint_composition_keeps_addressed_random_realization():
    _, bars, _ = carry()
    news = StressComponent('news_candle', .08, 'log_return', start=1, stop=4)
    jump = StressComponent('jump', -.1, 'log_return', start=1, stop=3)
    alone = transform_ohlcv(bars, Scenario((news,), seed=91), path_id=2)['A']
    joint = transform_ohlcv(bars, Scenario((jump, news), seed=91), path_id=2)['A']
    expected = np.ones(len(alone))
    expected[1:] = np.exp(-.1)
    np.testing.assert_allclose(joint.close / alone.close, expected)
    other_path = transform_ohlcv(bars, Scenario((news,), seed=91), path_id=3)['A']
    assert not np.allclose(alone.close, other_path.close)


def test_finite_stop_jump_remains_in_price_after_event_window():
    _, bars, _ = carry()
    shocked = transform_ohlcv(bars, Scenario((StressComponent('jump', -.1, 'log_return',
                                                             start=1, stop=3),)))['A']
    expected = bars['A'].close.copy()
    expected.iloc[1:] *= np.exp(-.1)
    pd.testing.assert_series_equal(shocked.close, expected)
    assert shocked.close.iloc[3] == shocked.close.iloc[2]
