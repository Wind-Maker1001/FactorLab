import json
from dataclasses import FrozenInstanceError

import numpy as np
import pandas as pd
import pytest

from factorlab.research.strategy_stress.scenarios import (
    COMPONENT_UNITS, Scenario, StressComponent, apply_indicator_error,
    transform_ohlcv,
)


def market(n=8):
    close = np.arange(n, dtype=float) + 100
    return pd.DataFrame(dict(open=close - 1, high=close + 2, low=close - 2,
                             close=close, volume=np.full(n, 10.),
                             mark_price=close + .5, funding_rate=np.full(n, .001)),
                        index=pd.date_range('2025-01-01', periods=n, freq='h', tz='UTC'))


def test_frozen_versioned_round_trip_and_order():
    scenario = Scenario([StressComponent('jump', .1, 'log_return'),
                         StressComponent('liquidity', .5, 'multiplier')], seed=11)
    encoded = json.loads(json.dumps(scenario.to_dict(), allow_nan=False))
    assert Scenario.from_dict(encoded) == scenario
    assert isinstance(scenario.components, tuple)
    with pytest.raises(FrozenInstanceError):
        scenario.seed = 5
    with pytest.raises(ValueError, match='version'):
        Scenario(version=2)
    with pytest.raises(ValueError, match='component/unit'):
        StressComponent('fees', .01, 'fraction')


def test_rng_is_path_addressed_and_not_scenario_addressed():
    one = Scenario(seed=14, name='one')
    two = Scenario(seed=14, name='two', components=(StressComponent('fees', 3, 'bps'),))
    np.testing.assert_array_equal(one.rng(7, 'event').normal(size=10),
                                  two.rng(7, 'event').normal(size=10))
    assert not np.array_equal(one.rng(7).normal(size=10), one.rng(8).normal(size=10))


def test_all_capabilities_explicit_and_unsupported_not_ignored():
    components = tuple(StressComponent(kind, 0, units[0]) for kind, units in COMPONENT_UNITS.items())
    scenario = Scenario(components)
    reasons = scenario.validate_capabilities({'fees'})
    assert len(reasons) == len(components) - 1
    assert all('unsupported' in reason for reason in reasons)
    with pytest.raises(ValueError, match='unsupported capability'):
        transform_ohlcv({'a': market()}, Scenario((StressComponent('delay', 1, 'bars'),)))


def test_ohlc_base_volume_and_declared_mark_scaling():
    original = market()
    scenario = Scenario((StressComponent('jump', .2, 'log_return', start=2,
                                          parameters={'scale_mark': True}),))
    frame = transform_ohlcv({'a': original}, scenario)['a']
    pd.testing.assert_frame_equal(original, market())
    np.testing.assert_allclose(frame.loc[frame.index[2]:, 'close'], original.close.iloc[2:] * np.exp(.2))
    np.testing.assert_array_equal(frame.volume, original.volume)
    np.testing.assert_array_equal(frame.funding_rate, original.funding_rate)
    np.testing.assert_allclose(frame.mark_price.iloc[2:], original.mark_price.iloc[2:] * np.exp(.2))
    assert (frame.high >= frame[['open', 'close']].max(axis=1)).all()
    assert (frame.low <= frame[['open', 'close']].min(axis=1)).all()
    liquidity = transform_ohlcv({'a': frame}, Scenario((StressComponent('liquidity', .25, 'multiplier'),)))['a']
    np.testing.assert_allclose(liquidity.volume, original.volume * .25)
    pd.testing.assert_series_equal(liquidity.close, frame.close)


def test_shared_news_event_and_prefix_causality():
    component = StressComponent('news_candle', .03, 'log_return', parameters={'event_key': 'shared'})
    scenario = Scenario((component,), seed=5)
    a = market()
    b = market() * 2
    result = transform_ohlcv({'b': b, 'a': a}, scenario, path_id=7)
    np.testing.assert_allclose(result['a'].close / a.close, result['b'].close / b.close)
    prefix = transform_ohlcv({'a': a.iloc[:4]}, scenario, path_id=7)['a']
    pd.testing.assert_frame_equal(prefix, result['a'].iloc[:4])
    renamed = transform_ohlcv({'a': a}, Scenario((component,), seed=5, name='different'), path_id=7)['a']
    pd.testing.assert_frame_equal(renamed, result['a'])


def test_volatility_scales_log_returns_not_volume():
    source = market()
    result = transform_ohlcv({'a': source}, Scenario((StressComponent('volatility', 2, 'multiplier'),)))['a']
    np.testing.assert_allclose(np.diff(np.log(result.close)), 2 * np.diff(np.log(source.close)))
    np.testing.assert_array_equal(result.volume, source.volume)


def test_indicator_errors_causal_lag_and_noise():
    values = pd.Series(np.arange(10, dtype=float))
    component = StressComponent('indicator_error', .1, 'fraction', parameters={'lag_bars': 2, 'noise': True})
    scenario = Scenario(seed=3)
    full = apply_indicator_error(values, component, scenario=scenario, path_id=2)
    prefix = apply_indicator_error(values.iloc[:6], component, scenario=scenario, path_id=2)
    pd.testing.assert_series_equal(prefix, full.iloc[:6])
    assert full.iloc[:2].isna().all()
    changed = values.copy()
    changed.iloc[6:] = 1000
    pd.testing.assert_series_equal(
        apply_indicator_error(changed, component, scenario=scenario, path_id=2).iloc[:8], full.iloc[:8])


def test_unknown_parameters_and_misaligned_assets_rejected():
    with pytest.raises(ValueError, match='unsupported parameters'):
        transform_ohlcv({'a': market()}, Scenario((StressComponent('jump', .1, 'log_return', parameters={'ignored': 1}),)))
    with pytest.raises(ValueError, match='calendars'):
        transform_ohlcv({'a': market(), 'b': market().iloc[1:]}, Scenario())
