import numpy as np
import pandas as pd
import pytest
from pandas.testing import assert_frame_equal

from factorlab.research.multi_mechanism_signals import (
    HOURS_PER_YEAR, candidates, controls, target_weights,
)


@pytest.fixture
def close():
    rng = np.random.default_rng(2403)
    returns = rng.normal(0.0001, 0.006, (900, 4))
    return pd.DataFrame(100 * np.exp(returns.cumsum(axis=0)),
                        index=pd.date_range('2024-01-01', periods=900, freq='h', tz='UTC'),
                        columns=['A', 'B', 'C', 'D'])


def test_catalog():
    definitions = candidates()
    assert len(definitions) == len({c['id'] for c in definitions}) == 24
    assert {c['family'] for c in definitions} == {
        'trend', 'mean_reversion', 'cross_section', 'risk_overlay'}
    assert all(c['short_hours'] < c['long_hours'] for c in definitions)
    definitions[0]['long_hours'] = 1
    assert candidates()[0]['long_hours'] == 168


@pytest.mark.parametrize('candidate', candidates(), ids=lambda c: c['id'])
def test_causal_prefix_and_future_perturbation(close, candidate):
    funding = close * 0 - 0.0001
    full = target_weights(close, candidate, funding)
    cut = 680
    assert_frame_equal(full.iloc[:cut], target_weights(close.iloc[:cut], candidate, funding.iloc[:cut]))
    changed = close.copy()
    changed.iloc[cut:] *= np.linspace(2, 4, len(close) - cut)[:, None]
    changed_funding = funding.copy()
    changed_funding.iloc[cut:] = 1.0
    assert_frame_equal(full.iloc[:cut], target_weights(changed, candidate, changed_funding).iloc[:cut])
    assert np.isfinite(full.to_numpy()).all()
    assert (full >= 0).all().all()
    assert (full.sum(axis=1) <= 1 + 1e-12).all()
    assert (full.iloc[:candidate['long_hours']] == 0).all().all()


@pytest.mark.parametrize('mechanism', ['relative_strength', 'cross_momentum', 'rank_risk'])
def test_cross_section_shared_budget_and_column_equivariance(close, mechanism):
    candidate = next(c for c in candidates() if c['mechanism'] == mechanism)
    weights = target_weights(close, candidate)
    assert (weights.sum(axis=1) <= 1 + 1e-12).all()
    assert (weights.sum(axis=1) > 0).any()
    reversed_close = close[close.columns[::-1]]
    assert_frame_equal(weights, target_weights(reversed_close, candidate)[close.columns], atol=1e-12, rtol=1e-12)


def test_covariance_risk_target(close):
    candidate = next(c for c in candidates() if c['mechanism'] == 'vol_target')
    weights = target_weights(close, candidate)
    equal_return = close.pct_change(fill_method=None).mean(axis=1)
    vol = equal_return.rolling(candidate['long_hours']).std() * np.sqrt(HOURS_PER_YEAR)
    expected_gross = (0.15 / vol).clip(upper=1).fillna(0)
    np.testing.assert_allclose(weights.sum(axis=1), expected_gross, atol=1e-12)
    assert (weights.sum(axis=1).iloc[504:] < 1).all()


def test_published_funding_forward_only(close):
    candidate = next(c for c in candidates() if c['mechanism'] == 'funding_filter')
    funding = close * np.nan
    funding.iloc[600, 0] = -0.0001
    funding.iloc[700, 0] = 0.0001
    weights = target_weights(close, candidate, funding)
    assert (weights.iloc[:600] == 0).all().all()
    assert (weights.iloc[600:700, 0] > 0).all()
    assert (weights.iloc[700:] == 0).all().all()
    assert (weights.iloc[:, 1:] == 0).all().all()
    with pytest.raises(ValueError, match='published funding'):
        target_weights(close, candidate)


def test_controls(close):
    cash, bh = controls()
    assert (target_weights(close, cash) == 0).all().all()
    weights = target_weights(close, bh)
    expected = close.div(close.iloc[0])
    expected = expected.div(expected.sum(axis=1), axis=0)
    assert_frame_equal(weights, expected)


def test_flat_prices_and_input_contract(close):
    flat = close * 0 + 100
    candidate = next(c for c in candidates() if c['mechanism'] == 'vol_target')
    result = target_weights(flat, candidate)
    np.testing.assert_allclose(result.iloc[168:].sum(axis=1), 1)
    with pytest.raises(ValueError, match='hourly'):
        target_weights(close.iloc[::2], candidate)
    with pytest.raises(ValueError, match='positive finite'):
        target_weights(close * 0, candidate)
