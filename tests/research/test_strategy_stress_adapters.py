import pandas as pd
import pytest

from factorlab.research.multi_mechanism_execution import replay
from factorlab.research.strategy_stress.adapters import FundingCarryReplayAdapter, GridReplayAdapter
from factorlab.research.strategy_stress.scenarios import Scenario, StressComponent


def carry_inputs():
    index = pd.date_range('2024-01-01', periods=5, freq='D', tz='UTC')
    bars = {'A': pd.DataFrame(dict(open=100., high=100., low=100., close=100., volume=10000.), index=index)}
    weights = pd.DataFrame({'A': [.5]}, index=index[:1])
    funding = {'A': pd.DataFrame({'timestamp': index[1:], 'rate': .001, 'mark': 100.})}
    rules = {'A': dict(stepSize='.01', minQty='.01', minNotional='1', tickSize='.01')}
    return index, bars, weights, funding, rules


def test_funding_zero_baseline_is_native_and_receipts_are_actual():
    index, bars, weights, funding, rules = carry_inputs()
    execution = dict(fee_rate=.0005, slippage_bps=3, participation=1)
    adapter = FundingCarryReplayAdapter(bars, weights, funding, rules, start=index[0], end=index[-1],
                                      execution=execution, estimand='fixed_intent')
    actual = adapter.replay()
    expected = replay(bars, weights, funding, rules, index[0], index[-1], output_level='full', **execution)
    pd.testing.assert_frame_equal(actual.native['daily'], expected['daily'])
    pd.testing.assert_frame_equal(actual.native['fills'], expected['fills'])
    assert actual.receipts.notional.sum() == pytest.approx((expected['fills'].quantity * expected['fills'].price).sum())
    assert actual.daily.equity.iloc[-1] == expected['daily'].equity.iloc[-1]


def test_funding_knobs_map_to_native_not_posthoc_costs():
    index, bars, weights, funding, rules = carry_inputs()
    adapter = FundingCarryReplayAdapter(bars, weights, funding, rules, start=index[0], end=index[-1],
                                      estimand='fixed_intent')
    scenario = Scenario(components=(StressComponent('fees', 10, 'bps'),
                                    StressComponent('delay', 1, 'bars'),
                                    StressComponent('fill', .5, 'fraction')))
    actual = adapter.replay(scenario)
    expected = replay(bars, weights, funding, rules, index[0], index[-1], fee_rate=.001,
                      delay_bars=1, fill_ratio=.5, output_level='full')
    pd.testing.assert_frame_equal(actual.native['daily'], expected['daily'])
    pd.testing.assert_frame_equal(actual.native['fills'], expected['fills'])


def test_strategy_estimand_rebuilds_intent_and_rejects_implicit_fixed_weights():
    index, bars, weights, funding, rules = carry_inputs()
    with pytest.raises(ValueError, match='intent_factory'):
        FundingCarryReplayAdapter(bars, weights, funding, rules, start=index[0], end=index[-1])
    seen = []
    def intent_factory(changed, events, parameters, *, scenario, path_id):
        seen.append(changed['A'].close.copy())
        return weights
    adapter = FundingCarryReplayAdapter(bars, weights, funding, rules, start=index[0], end=index[-1],
                                      intent_factory=intent_factory)
    adapter.replay()
    assert len(seen) == 1
    pd.testing.assert_series_equal(seen[0], bars['A'].close)


def test_unsupported_mechanisms_have_explicit_reasons():
    index, bars, weights, funding, rules = carry_inputs()
    adapter = FundingCarryReplayAdapter(bars, weights, funding, rules, start=index[0], end=index[-1],
                                      estimand='fixed_intent')
    scenario = Scenario(components=(StressComponent('impact', 5, 'bps'),))
    assert adapter.validate_capabilities(scenario)
    with pytest.raises(ValueError, match='impact'):
        adapter.replay(scenario)
    grid = GridReplayAdapter([], None, None, execution={'scenario': 'CLOSE_ONLY_SCENARIO'})
    assert grid.validate_capabilities(Scenario(components=(StressComponent('delay', 1, 'bars'),)))
    assert grid.validate_capabilities(Scenario(components=(StressComponent('capacity', .1, 'fraction'),)))
