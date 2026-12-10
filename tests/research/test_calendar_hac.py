"""Independent trading-slot Bartlett sandwich regressions."""
import math

import numpy as np
import pandas as pd
import pytest
from scipy.stats import norm

from factorlab.evaluation.research import hac_mean_se as research_se, paired_daily, summarize_daily
from factorlab.metrics.robustness import RobustnessError, RobustnessOptions, hac_mean_se, mean_uncertainty


def oracle(values, lag=20, segments=None):
    observed = [(i, float(x)) for i, x in enumerate(values) if np.isfinite(x)]
    if len(observed) < 2:
        return None
    mean = sum(x for _, x in observed) / len(observed)
    runs = [0] * len(values)
    if segments is not None:
        for i in range(1, len(values)):
            runs[i] = runs[i - 1] + (segments[i] != segments[i - 1])
    terms = []
    for i, x in observed:
        for j, y in observed:
            distance = abs(i - j)
            if runs[i] == runs[j] and distance <= lag:
                terms.append((1 - distance / (lag + 1)) * (x - mean) * (y - mean))
    return math.sqrt(max(math.fsum(terms), 0.0)) / len(observed)


def daily(values, model='a', folds=None):
    return pd.DataFrame(dict(model_id=model, fold=0 if folds is None else folds,
        date=pd.bdate_range('2025-01-02', periods=len(values)), rank_ic=values,
        observations=10, top_bottom_raw_price_change=0.0))


@pytest.mark.parametrize('values', [
    [.8, -.4, np.nan, np.nan, np.nan, .2, -.6],
    [.8, -.4, .3, -.1, .5, .2, -.6],
    [.8, -.4, np.nan, -.1, .5, .2, -.6],
    [np.nan, .8, -.4, .2, -.6, np.nan, np.nan],
    [], [np.nan] * 7, [np.nan, .2, np.nan], [0.] * 7, [.3] * 7,
])
@pytest.mark.parametrize('lag', [0, 1, 3, 20])
def test_helpers_against_independent_slot_pair_oracle(values, lag):
    expected = oracle(values, lag)
    for helper in (hac_mean_se, research_se):
        actual = helper(values, lag)
        if expected is None:
            assert actual is None
        else:
            assert actual == pytest.approx(expected, abs=1e-14)


def test_original_counterexample_public_summary_and_pair():
    values = [.8, -.4, np.nan, np.nan, np.nan, .2, -.6]
    frame = daily(values)
    summary = summarize_daily(frame.sample(frac=1, random_state=7), ['model_id']).iloc[0]
    paired = paired_daily(pd.concat([frame, daily([0.] * 7, 'b')])).iloc[0]
    assert oracle(values) == pytest.approx(.09880235200593546)
    assert summary.hac20_se == pytest.approx(oracle(values))
    assert paired.hac20_se == pytest.approx(oracle(values))
    assert summary.effective_cross_sections == paired.paired_dates == 4
    assert summary.missing_rank_ic_dates == 3
    assert summary.security_days == 70
    assert summary.rank_ic == pytest.approx(0., abs=1e-16)
    assert summary.positive_date_ratio == paired.positive_difference_ratio == .5
    assert hac_mean_se([.8, -.4, .2, -.6]) == pytest.approx(.08309489698388176)


@pytest.mark.parametrize('values', [[np.nan] * 4, [np.nan, .2, np.nan], [0.] * 4, [.3] * 4])
def test_public_degenerate_and_missing_contract(values):
    frame = daily(values)
    result = summarize_daily(frame, ['model_id']).iloc[0]
    pair = paired_daily(pd.concat([frame, daily([0.] * len(values), 'b')])).iloc[0]
    expected = oracle(values)
    if expected is None:
        assert result.hac20_se is None
        assert pair.hac20_se is None
    else:
        assert result.hac20_se == pair.hac20_se == 0.
    assert result.effective_cross_sections == pair.paired_dates == np.isfinite(values).sum()


def test_pair_alignment_preserves_asymmetric_and_joint_missing_slots():
    left = [.8, np.nan, .3, np.nan, -.4, .2, -.6]
    right = [.1, .2, np.nan, np.nan, .1, -.2, .1]
    frame = pd.concat([daily(left), daily(right, 'b')]).sample(frac=1, random_state=2)
    result = paired_daily(frame).iloc[0]
    delta = np.asarray(left) - right
    assert result.hac20_se == pytest.approx(oracle(delta))
    assert result.paired_dates == 4
    assert result.mean_rank_ic_difference == pytest.approx(np.nanmean(delta))
    assert result.positive_difference_ratio == .5
    # An absent row on just one side must align by label, never row position.
    sparse = frame.loc[~((frame.model_id == 'a') & (frame.date == daily(left).date.iloc[1]))]
    assert paired_daily(sparse).iloc[0].hac20_se == pytest.approx(oracle(delta))


@pytest.mark.parametrize('lag', [0, 1, 4, 20])
def test_independent_segments_do_not_join_even_when_labels_recur(lag):
    values = [.8, -.4, np.nan, .2, -.6, .7, -.2, .3]
    folds = [0, 0, 0, 1, 1, 1, 0, 0]
    assert hac_mean_se(values, lag, segments=folds) == pytest.approx(oracle(values, lag, folds))


def test_public_multifold_summary_and_pair():
    values = [.8, -.4, np.nan, .2, -.6, .7, -.2, .3]
    folds = [0] * 4 + [1] * 4
    frame = daily(values, folds=folds)
    # Repeated dates in independent folds are valid.
    frame.loc[4:, 'date'] = frame.date.iloc[:4].to_numpy()
    baseline = frame.assign(model_id='b', rank_ic=0.)
    expected = oracle(values, segments=folds)
    assert summarize_daily(frame, ['model_id']).iloc[0].hac20_se == pytest.approx(expected)
    assert paired_daily(pd.concat([frame, baseline])).iloc[0].hac20_se == pytest.approx(expected)
    assert expected != pytest.approx(oracle(values))
    per_fold = summarize_daily(frame, ['model_id', 'fold'])
    for fold in (0, 1):
        assert per_fold.loc[per_fold.fold == fold, 'hac20_se'].iloc[0] == pytest.approx(oracle(values[fold*4:fold*4+4]))


def test_mean_uncertainty_ci_count_and_segments_contract():
    values = np.sin(np.arange(30))
    values[[0, 4, 5, 17, 29]] = np.nan
    segments = [0] * 15 + [1] * 15
    options = RobustnessOptions(hac_lags=3, holding_days=1, bootstrap_block_days=2,
        bootstrap_repetitions=100, min_valid_days=4, min_coverage=.5)
    result = mean_uncertainty(values, signal_dates=30, options=options, segments=segments)
    expected = oracle(values, 3, segments)
    assert result['valid_dates'] == 25
    assert result['missing_metric_dates'] == 5
    assert result['calendar_slots'] == 30
    assert result['coverage'] == 25 / 30
    assert result['hac_standard_error'] == pytest.approx(expected)
    assert result['hac_ci_lower'] == pytest.approx(np.nanmean(values) - norm.ppf(.975) * expected)
    assert result['hac_ci_upper'] == pytest.approx(np.nanmean(values) + norm.ppf(.975) * expected)
    assert result['hac_p_value'] == pytest.approx(2 * norm.sf(abs(np.nanmean(values) / expected)))
    assert result['status'] == 'OK'


def test_duplicate_summary_and_pair_slots_rejected():
    frame = daily([.1, .2])
    frame = pd.concat([frame, frame.iloc[:1]])
    with pytest.raises(ValueError, match='unique fold/date'):
        summarize_daily(frame, ['model_id'])
    with pytest.raises(ValueError):
        paired_daily(frame)


@pytest.mark.parametrize('lag', [-1, True, 1.5])
def test_invalid_lag_rejected(lag):
    with pytest.raises(RobustnessError, match='nonnegative integer'):
        hac_mean_se([.1, .2], lag)
