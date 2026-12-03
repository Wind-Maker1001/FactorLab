"""Independent equations and exhaustive small-matrix selection diagnostics."""
from itertools import combinations
import math

import numpy as np
import pytest
from scipy.stats import norm, rankdata

from factorlab.metrics.overfitting import (
    SharpeSummary, deflated_sharpe_ratio_from_summary,
    bh_adjust, bhy_adjust, cscv_pbo, deflated_sharpe_ratio,
    expected_maximum_sharpe, minimum_backtest_length,
    minimum_track_record_length, normal_sharpe_haircut,
    probabilistic_sharpe_ratio, sharpe_summary, spectral_participation_rank,
)


def test_duplicate_trial_spectrum_stays_in_mathematical_range():
    x = np.random.default_rng(1906).normal(size=61)
    panel = np.column_stack([x, x, x])
    rank = spectral_participation_rank(panel)
    assert rank.status == 'ok'
    assert 1 <= rank.value <= 3
    assert expected_maximum_sharpe(rank.value, 0.).status == 'ok'


@pytest.fixture
def returns():
    return np.random.default_rng(712).normal(.002, .01, 503)


def test_psr_independent_moments_and_mintrl(returns):
    n = len(returns)
    mu = sum(returns) / n
    centered = returns - mu
    m2 = sum(centered ** 2) / n
    skew = sum(centered ** 3) / n / m2 ** 1.5
    kurt = sum(centered ** 4) / n / m2 ** 2
    sr = mu / np.std(returns, ddof=1)
    variance = 1 - skew * sr + (kurt - 1) * sr ** 2 / 4
    benchmark = .1
    expected = norm.cdf((sr - benchmark) * math.sqrt((n - 1) / variance))
    assert probabilistic_sharpe_ratio(returns, benchmark).value == pytest.approx(expected)
    length = minimum_track_record_length(returns, benchmark).value
    assert norm.cdf((sr - benchmark) * math.sqrt((length - 1) / variance)) == pytest.approx(.95)
    assert minimum_track_record_length(-abs(returns)).status == "unreachable"


def test_annualization_and_effective_rf(returns):
    annual_rf = .07
    excess = returns - ((1 + annual_rf) ** (1 / 365) - 1)
    a = sharpe_summary(returns, 365, annual_rf)
    b = sharpe_summary(excess, 1)
    assert a.sharpe == pytest.approx(b.sharpe)
    assert a.annualized_sharpe == pytest.approx(b.sharpe * np.sqrt(365))
    assert probabilistic_sharpe_ratio(returns, periods_per_year=365, risk_free_rate=annual_rf).value == pytest.approx(probabilistic_sharpe_ratio(excess, periods_per_year=1).value)


def test_expected_max_and_explicit_dsr(returns):
    n, variance = 30, .005
    reference = math.sqrt(variance) * ((1 - np.euler_gamma) * norm.ppf(1 - 1/n) + np.euler_gamma * norm.ppf(1 - 1/(n * math.e)))
    assert expected_maximum_sharpe(n, variance).value == pytest.approx(reference)
    assert deflated_sharpe_ratio(returns, trial_count=n, trial_sharpe_variance=variance).value == pytest.approx(probabilistic_sharpe_ratio(returns, reference).value)
    assert expected_maximum_sharpe(1, variance).value == 0
    assert expected_maximum_sharpe(n, 0).value == 0
    assert minimum_backtest_length(.2, n).value == pytest.approx((reference / math.sqrt(variance) / .2) ** 2)
    # Original Theorem 3.1: about five years for 45 independent trials and annual SR=1.
    assert minimum_backtest_length(1.0, 45).value == pytest.approx(5.0, abs=.01)
    assert minimum_backtest_length(1 / math.sqrt(365), 45).value / 365 == pytest.approx(
        minimum_backtest_length(1.0, 45).value)
    assert minimum_backtest_length(0, n).status == "unreachable"
    with pytest.raises(ValueError):
        expected_maximum_sharpe(10, -.1)


def test_published_dsr_numerical_example():
    # Bailey & Lopez de Prado, The Deflated Sharpe Ratio, pp. 9–10.
    summary = SharpeSummary(1250, 2.5 / math.sqrt(250), 2.5, -3., 10.)
    assert expected_maximum_sharpe(100, .5 / 250).value == pytest.approx(.1132, abs=.00005)
    assert deflated_sharpe_ratio_from_summary(summary, trial_count=100, trial_sharpe_variance=.5 / 250).value == pytest.approx(.9004, abs=.00005)
    assert deflated_sharpe_ratio_from_summary(summary, trial_count=46, trial_sharpe_variance=.5 / 250).value == pytest.approx(.9505, abs=.00005)


def test_bh_bhy_full_family():
    p = [.04, np.nan, .01, .03]
    expected = [.08, np.nan, .06, .08]
    assert bh_adjust(p, family_size=6) == pytest.approx(expected, nan_ok=True)
    h = sum(1 / i for i in range(1, 7))
    assert bhy_adjust(p, 6) == pytest.approx(np.array(expected) * h, nan_ok=True)
    assert bh_adjust([.3, .001, .001, np.nan]) == pytest.approx([.4, .002, .002, np.nan], nan_ok=True)
    assert bh_adjust([]).size == 0
    with pytest.raises(ValueError):
        bhy_adjust([.1], 0)
    with pytest.raises(ValueError):
        bh_adjust([np.inf])


@pytest.mark.parametrize("method", ["bonferroni", "bhy"])
@pytest.mark.parametrize("sr", [-2., 0., .7, 90.])
def test_haircut_stable_normal_inverse(method, sr):
    result = normal_sharpe_haircut(sr, 600, 1, method, 365)
    assert result.adjusted_sharpe == pytest.approx(sr, abs=1e-13)
    assert result.haircut_fraction == pytest.approx(0, abs=1e-13)
    adjusted = normal_sharpe_haircut(sr, 600, 10, method, 365)
    assert abs(adjusted.adjusted_sharpe) <= abs(sr) + 1e-13
    if sr:
        assert np.sign(adjusted.adjusted_sharpe) == np.sign(sr) or adjusted.adjusted_sharpe == 0
    if 0 < abs(sr) < 5:
        factor = 10 * (sum(1/i for i in range(1, 11)) if method == "bhy" else 1)
        p = min(1., 2 * norm.sf(abs(sr) * np.sqrt(600 / 365)) * factor)
        assert adjusted.adjusted_p_value == pytest.approx(p)
        assert abs(adjusted.adjusted_sharpe) == pytest.approx(norm.isf(p / 2) * np.sqrt(365/600))


def _manual_cscv(values, partitions):
    blocks = np.array_split(np.arange(len(values)), partitions)
    answers = []
    for selection in combinations(range(partitions), partitions // 2):
        inside = np.concatenate([blocks[i] for i in selection])
        outside = np.concatenate([blocks[i] for i in range(partitions) if i not in selection])
        a, b = values[inside], values[outside]
        sr = a.mean(axis=0) / a.std(axis=0, ddof=1)
        selected = np.flatnonzero(sr == sr.max())
        oos = b.mean(axis=0) / b.std(axis=0, ddof=1)
        ranks = rankdata(oos, method="average")[selected]
        answers.append(np.mean(ranks <= (values.shape[1] + 1) / 2))
    return np.mean(answers)


def test_cscv_complete_exhaustive_uneven_and_stream():
    values = np.random.default_rng(22).normal(size=(29, 5))
    result = cscv_pbo(values, 6, batch_size=3)
    assert result.pbo == pytest.approx(_manual_cscv(values, 6))
    assert result.total_splits == result.computed_splits == 20
    seen = []
    streamed = cscv_pbo(values, 6, batch_size=1, retain_splits=False, split_callback=seen.append)
    assert streamed.pbo == result.pbo
    assert not streamed.splits and len(seen) == 20
    assert cscv_pbo(values[:, [3, 0, 4, 1, 2]], 6).pbo == result.pbo


def test_cscv_symmetric_ties_and_duplicates():
    # Every IS candidate ties, OOS ties too: average rank is exactly the median.
    x = np.tile([-.02, .01, .04, -.01], 4)
    values = np.column_stack([x, x, x])
    result = cscv_pbo(values, 4)
    assert result.pbo == 1
    assert all(s.selected_candidates == (0, 1, 2) for s in result.splits)
    assert all(s.logits == (0., 0., 0.) for s in result.splits)
    # Equal IS first two candidates, unequal OOS; selection cannot depend on order.
    a = np.array([-.1, .1, -.2, .2, -.1, .3, -.2, .4])
    b = np.array([-.1, .1, -.2, .2, -.3, .1, -.4, .2])
    values = np.column_stack([a, b])
    assert cscv_pbo(values, 4).pbo == cscv_pbo(values[:, ::-1], 4).pbo
    assert any(len(s.selected_candidates) == 2 for s in cscv_pbo(values, 4).splits)


def test_noise_and_persistent_signal():
    rng = np.random.default_rng(129)
    noise = rng.normal(0, .01, (1200, 12))
    noise_result = cscv_pbo(noise, 8)
    signal = noise.copy()
    signal[:, 0] += .012
    signal_result = cscv_pbo(signal, 8)
    assert noise_result.pbo > .2
    assert signal_result.pbo == 0
    assert probabilistic_sharpe_ratio(signal[:, 0]).value > .999
    assert deflated_sharpe_ratio(signal[:, 0], trial_count=12, trial_sharpe_variance=.01).value > .999


def test_spectral_rank_duplicates_and_orthogonal():
    orthogonal = np.array([[1., 1.], [1., -1.], [-1., 1.], [-1., -1.]])
    assert spectral_participation_rank(orthogonal).value == pytest.approx(2)
    assert spectral_participation_rank(np.column_stack([orthogonal[:, 0]] * 7)).value == pytest.approx(1)
    assert spectral_participation_rank(orthogonal[:, :1]).value == pytest.approx(1)
    assert spectral_participation_rank(np.ones((8, 2))).reason == "zero_variance_candidate"


@pytest.mark.parametrize("values,reason", [([0., 0., 0.], "zero_variance"), ([1., 2.], "insufficient_history"), ([1., np.nan, 2.], "non_finite_returns"), ([1., np.inf, 2.], "non_finite_returns")])
def test_uncomputable_retains_calendar(values, reason):
    result = sharpe_summary(values)
    assert result.n_obs == len(values)
    assert result.reason == reason and result.sharpe is None
    assert probabilistic_sharpe_ratio(values).value is None


def test_bhy_log_tails_preserve_extreme_probability_information():
    logs = np.array([-1200., np.nan, -1100.])
    adjusted = bhy_adjust(logs, family_size=4, log_p_values=True)
    harmonic = sum(1 / i for i in range(1, 5))
    assert adjusted == pytest.approx([-1200 + math.log(4 * harmonic), np.nan,
                                     -1100 + math.log(2 * harmonic)], nan_ok=True)
    ordinary = np.array([.01, np.nan, .03])
    assert np.exp(bhy_adjust(np.log(ordinary), family_size=4, log_p_values=True)) == pytest.approx(
        bhy_adjust(ordinary, family_size=4), nan_ok=True)


def test_highly_correlated_candidates_remain_distinct_trials():
    rng = np.random.default_rng(1902)
    common = rng.normal(0, .01, (96, 1))
    values = common + rng.normal(0, .00001, (96, 4))
    assert spectral_participation_rank(values).value < 1.001
    result = cscv_pbo(values, 4)
    assert result.pbo == pytest.approx(_manual_cscv(values, 4))
    assert result.total_splits == 6


@pytest.mark.parametrize("values", [[True, False, True], ["1", "2", "3"]])
def test_non_numeric_return_inputs_are_rejected(values):
    with pytest.raises(ValueError, match="real"):
        sharpe_summary(values)
    with pytest.raises(ValueError, match="real"):
        cscv_pbo(np.tile(values, (8, 1)), 4)


def test_binary_return_moments_are_not_rejected_by_roundoff():
    values = np.r_[np.full(19, -.01), np.full(7, .02)]
    assert probabilistic_sharpe_ratio(values).status == "ok"


def test_cscv_degenerate_and_invalid():
    values = np.random.default_rng(17).normal(size=(16, 3))
    values[0, 0] = np.nan
    assert cscv_pbo(values, 4).reason == "non_finite_returns"
    values[0, 0] = 1
    values[:, 1] = 0
    result = cscv_pbo(values, 4)
    assert result.pbo is None and result.degenerate_splits == result.total_splits
    with pytest.raises(ValueError):
        cscv_pbo(values, 3)
    with pytest.raises(ValueError, match="max_splits"):
        cscv_pbo(values, 16, max_splits=100)
    assert cscv_pbo(np.ones((3, 2)), 4).reason == "insufficient_history"
    with pytest.raises(ValueError):
        sharpe_summary([1., 2., 3.], periods_per_year=0)
