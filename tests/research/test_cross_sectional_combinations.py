import numpy as np
import pandas as pd

from factorlab.research.cross_sectional_combinations import combine_scores


def sample():
    index = pd.date_range('2024-01-01', periods=12, tz='UTC')
    first = pd.DataFrame(np.arange(36).reshape(12, 3)/36, index=index, columns=list('ABC'))
    scores = {'a': first, 'b': first**2}
    selected = [dict(id='a-h1', score='a', direction=1, train_rank_ic=.1),
                dict(id='b-h3', score='b', direction=-1, train_rank_ic=-.2)]
    fold = dict(train=[index[0].isoformat(), index[7].isoformat()])
    return scores, selected, fold, first*.01


def test_training_ic_weights_and_missing_scores():
    scores, selected, fold, labels = sample()
    scores['b'].iloc[-1, 0] = np.nan
    result, metadata = combine_scores(scores, selected, fold, labels, method='train_ic_weighted')
    expected = scores['a']/3-scores['b']*2/3
    pd.testing.assert_frame_equal(result, expected, check_names=False)
    assert np.isclose(metadata['weights']['b-h3'], 2/3)
    assert pd.isna(result.iloc[-1, 0])


def test_ridge_ignores_unmatured_and_future_training_outcomes():
    scores, selected, fold, labels = sample()
    result, metadata = combine_scores(scores, selected, fold, labels, method='ridge')
    altered = labels.copy()
    altered.iloc[6:] = 100000
    changed, after = combine_scores(scores, selected, fold, altered, method='ridge')
    pd.testing.assert_frame_equal(result, changed)
    assert metadata['coefficients'] == after['coefficients']
    assert metadata['training_observations'] == 18
