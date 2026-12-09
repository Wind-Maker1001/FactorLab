import numpy as np
import pandas as pd
import pytest

from factorlab.portfolio.construction import construct_targets
from factorlab.research.cross_sectional_portfolios_frozen import construct_targets as frozen_targets


def sample():
    index = pd.date_range('2024-01-01', periods=4, tz='UTC')
    scores = pd.DataFrame([[4., 3., 2., 1.]]*4, index=index, columns=list('ABCD'))
    vol = scores*0+.2
    beta = pd.DataFrame([[2., 2., 1., 1.]]*4, index=index, columns=scores.columns)
    return scores, vol, beta


@pytest.mark.parametrize('method', ['notional_neutral', 'beta_neutral', 'risk_budget'])
def test_incremental_restore_preserves_shared_portfolio_controls(method):
    import json

    index = pd.date_range('2025-01-01', periods=15, tz='UTC')
    rng = np.random.default_rng(31)
    columns = list('HGFEDCBA')
    scores = pd.DataFrame(rng.normal(size=(15, 8)), index=index, columns=columns)
    scores.iloc[4, :3] = np.nan
    scores.iloc[9] = np.nan
    vol = pd.DataFrame(rng.uniform(.1, .5, (15, 8)), index=index, columns=columns)
    beta = pd.DataFrame(rng.uniform(.5, 2., (15, 8)), index=index, columns=columns)
    settings = dict(method=method, k=3, rebalance_days=3, exit_buffer=1,
                    minimum_holding_days=2, weight_change_threshold=.01, max_adjustment=.07)
    expected, expected_state = construct_targets(scores, vol, beta, **settings, return_state=True)
    state, chunks = None, []
    for row in range(len(scores)):
        target, state = construct_targets(
            scores.iloc[[row]], vol.iloc[[row]], beta.iloc[[row]],
            **settings, initial_state=state, return_state=True)
        state = json.loads(json.dumps(state))
        chunks.append(target)
    pd.testing.assert_frame_equal(pd.concat(chunks), expected)
    assert state == expected_state


@pytest.mark.parametrize('method', ['equal', 'risk_adjusted', 'inverse_volatility', 'rank_buffer'])
@pytest.mark.parametrize('controls', [
    {},
    dict(rebalance_days=3, exit_buffer=2, minimum_holding_days=4,
         weight_change_threshold=.03, max_adjustment=.09),
])
def test_long_only_extraction_preserves_frozen_weights_and_causal_cash(method, controls):
    index = pd.date_range('2025-01-01', periods=18, tz='UTC')
    rng = np.random.default_rng(617)
    scores = pd.DataFrame(rng.integers(-2, 4, (18, 6)).astype(float),
                          index=index, columns=list('FEDCBA'))
    scores.iloc[3, :4] = np.nan
    scores.iloc[7] = np.nan
    vol = pd.DataFrame(rng.uniform(.1, .5, (18, 6)), index=index, columns=scores.columns)
    vol.iloc[5, :4] = 0.
    beta = scores*0+1.
    settings = dict(method=method, k=3, gross=.7, **controls)
    actual = construct_targets(scores, vol, beta, **settings)
    pd.testing.assert_frame_equal(actual, frozen_targets(scores, vol, beta, **settings),
                                  check_exact=True)
    pd.testing.assert_frame_equal(
        actual.iloc[:9], construct_targets(scores.iloc[:9], vol.iloc[:9], beta.iloc[:9], **settings),
        check_exact=True)
    assert actual.iloc[7].eq(0).all()
    assert (actual.sum(axis=1) <= .7+1e-12).all()


def test_frozen_method_does_not_silently_discard_continuation():
    scores, vol, beta = sample()
    with pytest.raises(ValueError, match='neutral method'):
        construct_targets(scores, vol, beta, method='equal', k=2, initial_state={})
    with pytest.raises(ValueError, match='neutral method'):
        construct_targets(scores, vol, beta, method='equal', k=2, return_state=True)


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


def test_buffer_overlap_defect_refills_both_sides():
    scores, vol, beta = sample()
    scores.iloc[1:] = [1., 4., 3., 2.]
    kwargs = dict(method='notional_neutral', k=2, exit_buffer=1)
    old = frozen_targets(scores, vol, beta, **kwargs)
    target = construct_targets(scores, vol, beta, **kwargs)
    assert (old.iloc[1] < 0).sum() == 1
    assert ((target > 0).sum(axis=1) == 2).all()
    assert ((target < 0).sum(axis=1) == 2).all()
    assert np.max(np.abs(target.sum(axis=1))) <= 1e-10
    assert np.allclose(target.abs().sum(axis=1), .8)


@pytest.mark.parametrize('method', ['notional_neutral', 'risk_budget', 'beta_neutral'])
def test_shortage_shrinks_equal_counts_and_budget(method):
    scores, vol, beta = sample()
    target = construct_targets(scores, vol, beta, method=method, k=3)
    assert ((target > 0).sum(axis=1) == 2).all()
    assert ((target < 0).sum(axis=1) == 2).all()
    assert np.allclose(target.abs().sum(axis=1), .8*2/3)
    assert target.abs().max().max() <= .8/3
    exposure = beta if method == 'beta_neutral' else 1
    assert np.max(np.abs((target*exposure).sum(axis=1))) <= 1e-10
    scores.iloc[:, 1:] = np.nan
    assert not construct_targets(scores, vol, beta, method=method, k=3).any().any()


def test_shortage_preserves_relative_inverse_risk_weights():
    scores, vol, beta = sample()
    vol['A'] = .1
    target = construct_targets(scores, vol, beta, method='risk_budget', k=3)
    assert np.allclose(target.A, target.B*2)
    assert np.allclose(target.abs().sum(axis=1), .8*2/3)


@pytest.mark.parametrize('method', ['notional_neutral', 'risk_budget', 'beta_neutral'])
def test_ties_and_column_permutations_have_identical_paths(method):
    scores, vol, beta = sample()
    scores.iloc[1:] = 1.
    kwargs = dict(method=method, k=2, exit_buffer=2, minimum_holding_days=2,
                  max_adjustment=.11, weight_change_threshold=.03)
    expected = construct_targets(scores, vol, beta, **kwargs)
    order = list('DCAB')
    actual = construct_targets(scores[order], vol[order], beta[order], **kwargs)
    pd.testing.assert_frame_equal(expected, actual[scores.columns])
    tied = scores*0
    target = construct_targets(tied, vol, beta, method=method, k=2)
    assert (target.iloc[0][list('AB')] > 0).all()
    assert (target.iloc[0][list('CD')] < 0).all()


@pytest.mark.parametrize('method', ['notional_neutral', 'risk_budget', 'beta_neutral'])
def test_missing_inputs_force_neutral_exit_between_rebalances(method):
    scores, vol, beta = sample()
    if method == 'beta_neutral':
        beta.loc[beta.index[1], 'A'] = np.nan
    elif method == 'risk_budget':
        vol.loc[vol.index[1], 'A'] = 0
    else:
        scores.loc[scores.index[1], 'A'] = np.nan
    target = construct_targets(scores, vol, beta, method=method, k=2,
                               rebalance_days=3, max_adjustment=.03,
                               weight_change_threshold=.02, minimum_holding_days=8)
    assert target.A.iloc[0] > 0
    assert target.A.iloc[1] == 0
    exposure = beta.fillna(0) if method == 'beta_neutral' else 1
    assert np.max(np.abs((target*exposure).sum(axis=1))) <= 1e-10


def test_beta_changes_between_rebalances_are_neutralized_causally():
    scores, vol, beta = sample()
    beta.loc[beta.index[1]:, 'A'] = 9.
    target = construct_targets(scores, vol, beta, method='beta_neutral', k=2,
                               rebalance_days=3, max_adjustment=.04)
    assert np.max(np.abs((target*beta).sum(axis=1))) <= 1e-10
    changed = beta.copy()
    changed.iloc[2:] *= -3
    causal = construct_targets(scores, vol, changed, method='beta_neutral', k=2,
                               rebalance_days=3, max_adjustment=.04)
    pd.testing.assert_frame_equal(target.iloc[:2], causal.iloc[:2])


def test_beta_budget_becoming_infeasible_forces_full_exit_before_rebalance():
    scores, vol, beta = sample()
    beta.iloc[1:] = 0.
    target = construct_targets(scores, vol, beta, method='beta_neutral', k=2,
                               rebalance_days=3, max_adjustment=.04)
    assert target.iloc[0].abs().sum() > 0
    assert not target.iloc[1:].any().any()


@pytest.mark.parametrize('betas', [[1., 1., -1., -1.], [0., 0., 0., 0.],
                                  [np.nan]*4])
def test_infeasible_beta_budgets_are_zero(betas):
    scores, vol, beta = sample()
    beta.iloc[:] = betas
    assert not construct_targets(scores, vol, beta, method='beta_neutral', k=2).any().any()


@pytest.mark.parametrize('method', ['notional_neutral', 'risk_budget', 'beta_neutral'])
def test_continuous_rebalance_reversal_and_joint_controls(method):
    index = pd.date_range('2024-01-01', periods=16, tz='UTC')
    scores = pd.DataFrame([[6., 5., 4., 3., 2., 1.]]*16,
                          index=index, columns=list('ABCDEF'))
    scores.iloc[5:] *= -1
    vol = scores*0+np.array([.1, .4, .2, .3, .7, .5])
    beta = scores*0+np.array([1., 3., 2., .5, 4., 1.5])
    target = construct_targets(scores, vol, beta, method=method, k=2,
                               max_adjustment=.07, weight_change_threshold=.025)
    exposure = beta if method == 'beta_neutral' else 1
    assert np.max(np.abs((target*exposure).sum(axis=1))) <= 1e-10
    assert (target.abs().sum(axis=1) <= .8+1e-10).all()
    delta = target.diff().fillna(target.iloc[0])
    assert delta.abs().max().max() <= .07+1e-10
    assert target.A.iloc[0] > 0
    assert target.A.iloc[-1] < 0


def test_young_membership_precedes_fresh_rank_then_reverses_on_expiry():
    scores, vol, beta = sample()
    scores.iloc[1:] *= -1
    target = construct_targets(scores, vol, beta, method='notional_neutral', k=1,
                               minimum_holding_days=2)
    assert (target.A.iloc[:2] > 0).all()
    assert (target.D.iloc[:2] < 0).all()
    assert (target.A.iloc[2:] < 0).all()
    assert (target.D.iloc[2:] > 0).all()


def test_buffered_incumbents_precede_conflicting_fresh_claims():
    scores, vol, beta = sample()
    scores.iloc[1:] *= -1
    target = construct_targets(scores, vol, beta, method='notional_neutral', k=1,
                               exit_buffer=3)
    assert (target.A > 0).all()
    assert (target.D < 0).all()


@pytest.mark.parametrize('method', ['notional_neutral', 'risk_budget', 'beta_neutral'])
def test_complete_randomized_paths_remain_neutral_and_permutation_invariant(method):
    rng = np.random.default_rng(5901)
    index = pd.date_range('2024-01-01', periods=90, freq='12h', tz='UTC')
    columns = list('ABCDEFGH')
    scores = pd.DataFrame(rng.integers(-3, 4, size=(90, 8)).astype(float),
                          index=index, columns=columns)
    vol = pd.DataFrame(rng.uniform(.05, .8, size=(90, 8)), index=index, columns=columns)
    beta = pd.DataFrame(rng.uniform(.2, 3, size=(90, 8)), index=index, columns=columns)
    scores.values[rng.random((90, 8)) < .1] = np.nan
    beta.values[rng.random((90, 8)) < .08] = np.nan
    kwargs = dict(method=method, k=3, rebalance_days=2, exit_buffer=2,
                  minimum_holding_days=3, max_adjustment=.04,
                  weight_change_threshold=.035)
    target = construct_targets(scores, vol, beta, **kwargs)
    exposure = beta.fillna(0) if method == 'beta_neutral' else 1
    assert np.max(np.abs((target*exposure).sum(axis=1))) <= 1e-10
    assert (target.abs().sum(axis=1) <= .8+1e-10).all()
    assert not target.where(scores.isna(), 0).any().any()
    if method == 'beta_neutral':
        assert not target.where(beta.isna(), 0).any().any()
    order = list('HCADEBFG')
    reordered = construct_targets(scores[order], vol[order], beta[order], **kwargs)
    pd.testing.assert_frame_equal(target, reordered[columns])
    prefix = construct_targets(scores.iloc[:41], vol.iloc[:41], beta.iloc[:41], **kwargs)
    pd.testing.assert_frame_equal(target.iloc[:41], prefix)


@pytest.mark.parametrize('method', ['equal', 'risk_adjusted', 'inverse_volatility', 'rank_buffer'])
def test_long_only_paths_preserve_frozen_behavior(method):
    scores, vol, beta = sample()
    scores.iloc[2:] *= -1
    kwargs = dict(method=method, k=2, exit_buffer=1, minimum_holding_days=2,
                  max_adjustment=.1, weight_change_threshold=.05)
    pd.testing.assert_frame_equal(construct_targets(scores, vol, beta, **kwargs),
                                  frozen_targets(scores, vol, beta, **kwargs))


@pytest.mark.parametrize('method', ['equal', 'risk_adjusted', 'inverse_volatility', 'rank_buffer'])
def test_sparse_long_only_migration_keeps_exact_frozen_arithmetic(method):
    scores, vol, beta = sample()
    scores = scores[list('DCAB')]
    scores.iloc[1, 0] = np.nan
    scores.iloc[2] = [1., 1., 1., 1.]
    scores.iloc[3] = np.nan
    vol.loc[:, 'A'] = .13
    vol.loc[:, 'B'] = .37
    kwargs = dict(method=method, k=2, rebalance_days=3, exit_buffer=2,
                  minimum_holding_days=2, max_adjustment=.13,
                  weight_change_threshold=.07)
    actual = construct_targets(scores, vol, beta, **kwargs)
    expected = frozen_targets(scores, vol, beta, **kwargs)
    pd.testing.assert_frame_equal(actual, expected, check_exact=True)


def test_signed_target_consumer_keeps_sparse_signal_rows():
    from factorlab.research.alpha_discovery import signed_targets

    scores, vol, beta = sample()
    scores.iloc[2] = np.nan
    settings = dict(method='notional_neutral', k=1, gross=.8,
                    rebalance_days=3, minimum_distinct_scores=2)
    actual = signed_targets(scores, vol, beta, settings)
    expected = pd.DataFrame([[.4, 0., 0., -.4], [0., 0., 0., 0.],
                             [.4, 0., 0., -.4]],
                            index=scores.index[[0, 2, 3]], columns=scores.columns)
    pd.testing.assert_frame_equal(actual, expected, check_exact=True)
