import numpy as np
import pandas as pd

from factorlab.research.cross_sectional_portfolios import construct_targets


def sample():
    index = pd.date_range('2024-01-01', periods=4, tz='UTC')
    scores = pd.DataFrame([[4., 3., 2., 1.]]*4, index=index, columns=list('ABCD'))
    vol = scores*0+.2
    beta = pd.DataFrame([[2., 2., 1., 1.]]*4, index=index, columns=scores.columns)
    return scores, vol, beta


def test_beta_neutral_budgets_are_not_assumed_dollar_neutral():
    scores, vol, beta = sample()
    target = construct_targets(scores, vol, beta, method='beta_neutral', k=2)
    assert np.allclose((target*beta).sum(axis=1), 0)
    assert np.allclose(target.abs().sum(axis=1), .8)
    assert np.allclose(target.sum(axis=1), -.8/3)


def test_notional_neutral_and_inverse_risk_budgets():
    scores, vol, beta = sample()
    vol['A'] = .1
    target = construct_targets(scores, vol, beta, method='risk_budget', k=2)
    assert np.allclose(target.sum(axis=1), 0)
    assert np.allclose(target.abs().sum(axis=1), .8)
    assert np.allclose(target.A, target.B*2)


def test_disappearing_asset_requests_exit_between_rebalances():
    scores, vol, beta = sample()
    scores.loc[scores.index[1], 'A'] = np.nan
    target = construct_targets(scores, vol, beta, method='equal', k=2, rebalance_days=3)
    assert target.A.iloc[0] == .4
    assert target.A.iloc[1] == 0
    assert target.B.iloc[1] == .4


def test_future_ranks_do_not_change_prior_targets():
    scores, vol, beta = sample()
    kwargs = dict(method='rank_buffer', k=2, exit_buffer=1, max_adjustment=.1)
    target = construct_targets(scores, vol, beta, **kwargs)
    scores.iloc[2:] *= -1
    changed = construct_targets(scores, vol, beta, **kwargs)
    pd.testing.assert_frame_equal(target.iloc[:2], changed.iloc[:2])
    assert target.abs().sum(axis=1).le(.8+1e-12).all()


def test_holding_and_rebalance_timing_is_independent_of_datetime_unit():
    scores, vol, beta = sample()
    scores.iloc[1:] *= -1
    kwargs = dict(method='equal', k=1, rebalance_days=2, minimum_holding_days=1)
    expected = construct_targets(scores, vol, beta, **kwargs)
    for frame in (scores, vol, beta):
        frame.index = frame.index.as_unit('us')
    actual = construct_targets(scores, vol, beta, **kwargs)
    np.testing.assert_array_equal(actual.to_numpy(), expected.to_numpy())
