"""Frozen, trailing market regimes with explicit missing-data boundaries."""
from dataclasses import FrozenInstanceError

import numpy as np
import pandas as pd
import pytest
from pandas.testing import assert_frame_equal

from factorlab.errors import SchemaError
from factorlab.market.regime import (
    FrozenRegimeClassifier,
    RegimeSpecification,
    fit_regime_classifier,
    regime_diagnostics,
)
from tests.research.causal_invariants import assert_causal, future_variants


SPEC = RegimeSpecification(trend_window=4, volatility_window=3, minimum_fit_observations=12)


def prices(n=100):
    return pd.Series(100 * np.exp(np.cumsum(0.01 * np.sin(np.arange(n)))),
                     index=pd.date_range("2020-01-01", periods=n))


def test_training_thresholds_and_immutable_artifact():
    close = prices()
    train = close.iloc[:50]
    model = fit_regime_classifier(train, SPEC)
    assert isinstance(model, FrozenRegimeClassifier)
    momentum = train.pct_change(4, fill_method=None)
    vol = train.pct_change(fill_method=None).rolling(3).std()
    valid = pd.DataFrame({"momentum": momentum, "vol": vol}).dropna()
    assert model.trend_threshold == pytest.approx(valid.momentum.abs().quantile(0.33))
    assert model.volatility_threshold == pytest.approx(valid.vol.quantile(0.5))
    assert model.train_start == train.index[0]
    assert model.train_end == train.index[-1]
    assert model.spec is SPEC
    with pytest.raises(FrozenInstanceError):
        model.trend_threshold = 3
    with pytest.raises(FrozenInstanceError):
        SPEC.trend_window = 3
    before = (model.trend_threshold, model.volatility_threshold)
    altered = close.copy()
    altered.iloc[50:] *= np.exp(np.arange(50))
    model.transform(altered)
    assert (model.trend_threshold, model.volatility_threshold) == before
    assert_frame_equal(model.transform(close).iloc[:50], model.transform(train))


def test_frozen_transform_is_prefix_invariant():
    close = prices()
    model = fit_regime_classifier(close.iloc[:40], SPEC)
    cutoff = close.index[70]
    for _, changed in future_variants(close, cutoff):
        assert_causal(model.transform, close, cutoff, lambda data, time: changed)


def test_constant_warmup_and_missing_windows():
    close = pd.Series(10.0, index=pd.date_range("2020", periods=70))
    model = fit_regime_classifier(close.iloc[:30], SPEC)
    assert model.trend_threshold == model.volatility_threshold == 0
    result = model.transform(close)
    assert result.index.equals(close.index)
    assert list(result.columns) == ["trend", "volatility", "trend_strength", "realized_volatility"]
    assert result.trend.iloc[:4].eq("UNKNOWN").all()
    assert result.volatility.iloc[:3].eq("UNKNOWN").all()
    assert result.trend.iloc[4:].eq("RANGE").all()
    assert result.volatility.iloc[3:].eq("LOW").all()
    assert (result.iloc[4:][["trend_strength", "realized_volatility"]] == 0).all().all()
    close.iloc[40] = np.nan
    result = model.transform(close)
    assert result.trend.iloc[40:45].eq("UNKNOWN").all()
    assert result.volatility.iloc[40:44].eq("UNKNOWN").all()
    assert result.trend.iloc[45] == "RANGE"
    assert result.volatility.iloc[44] == "LOW"


def test_known_up_down_and_high_volatility():
    close = pd.Series(100.0, index=pd.date_range("2020", periods=100))
    model = fit_regime_classifier(close.iloc[:30], SPEC)
    close.iloc[30:50] = 100 * 1.1 ** np.arange(20)
    close.iloc[50:70] = close.iloc[49] * 0.9 ** np.arange(20)
    close.iloc[70:] = 100 * np.where(np.arange(30) % 2, 2.0, 0.5)
    result = model.transform(close)
    assert result.trend.iloc[35:50].eq("UP").all()
    assert result.trend.iloc[55:70].eq("DOWN").all()
    assert result.volatility.iloc[75:].eq("HIGH").all()


def test_extreme_finite_prices_and_empty_transform():
    model = fit_regime_classifier(prices(), SPEC)
    close = pd.Series(np.tile([1e-100, 1e100], 20), index=pd.date_range("2020", periods=40))
    result = model.transform(close)
    assert not np.isinf(result[["trend_strength", "realized_volatility"]].to_numpy()).any()
    assert model.transform(close.iloc[:0]).empty


@pytest.mark.parametrize("change", [
    lambda s: s.set_axis(pd.RangeIndex(len(s))),
    lambda s: s.set_axis([s.index[0]] * len(s)),
    lambda s: s.iloc[::-1],
    lambda s: s.mask(s.index == s.index[10], 0),
    lambda s: s.mask(s.index == s.index[10], -1),
    lambda s: s.mask(s.index == s.index[10], np.inf),
    lambda s: s.astype(str),
    lambda s: s.astype(bool),
    lambda s: s.astype(complex),
    lambda s: s.set_axis(pd.DatetimeIndex([pd.NaT] + list(s.index[1:]))),
])
def test_invalid_close_rejected_in_fit_and_transform(change):
    model = fit_regime_classifier(prices(), SPEC)
    bad = change(prices())
    with pytest.raises(SchemaError):
        fit_regime_classifier(bad, SPEC)
    with pytest.raises(SchemaError):
        model.transform(bad)


@pytest.mark.parametrize("kwargs", [
    {"trend_window": 0}, {"trend_window": True}, {"trend_window": 1.5},
    {"volatility_window": 1}, {"minimum_fit_observations": 0},
    {"trend_quantile": np.nan}, {"trend_quantile": -0.1},
    {"volatility_quantile": 1.1}, {"volatility_quantile": True},
])
def test_invalid_spec(kwargs):
    with pytest.raises(ValueError):
        RegimeSpecification(**kwargs)


def test_insufficient_complete_training_rows():
    with pytest.raises(ValueError, match="Insufficient"):
        fit_regime_classifier(prices(15), SPEC)
    close = prices()
    close.iloc[::4] = np.nan
    with pytest.raises(ValueError, match="Insufficient"):
        fit_regime_classifier(close, SPEC)


def test_diagnostics_do_not_bridge_unknowns():
    states = pd.DataFrame({
        "trend": ["UP", "UP", "UNKNOWN", "DOWN", "DOWN", "RANGE", "UP"],
        "volatility": ["LOW", "LOW", "UNKNOWN", "HIGH", "HIGH", "HIGH", "LOW"],
    })
    diagnostics = regime_diagnostics(states)
    trend = diagnostics["trend"]
    assert trend["sample_counts"] == {"UP": 3, "DOWN": 2, "RANGE": 1, "UNKNOWN": 1}
    assert trend["durations"] == {"UP": [2, 1], "DOWN": [2], "RANGE": [1], "UNKNOWN": [1]}
    assert trend["transitions"]["UP"]["DOWN"] == 0
    assert trend["transitions"]["DOWN"]["RANGE"] == 1
    assert trend["transitions"]["RANGE"]["UP"] == 1
    vol = diagnostics["volatility"]
    assert vol["transitions"]["LOW"]["HIGH"] == 0
    assert vol["transitions"]["HIGH"]["LOW"] == 1
    assert regime_diagnostics(states.iloc[:0])["trend"]["sample_counts"]["UNKNOWN"] == 0
    with pytest.raises(ValueError):
        regime_diagnostics(states.assign(trend=None))
