import numpy as np
import pandas as pd

from factorlab.research.cross_sectional_statistics import daily_diagnostics, train_direction


def test_missing_top_outcome_not_replaced_by_surviving_member():
    index = pd.date_range('2023-01-01', periods=2, tz='UTC')
    scores = pd.DataFrame([[1, 2, 3, 4, 5, 6]]*2, index=index, columns=list('ABCDEF'))
    labels = scores / 100
    labels.loc[index[0], 'F'] = np.nan
    actual = daily_diagnostics(scores, labels, min_assets=4, groups=3)
    assert pd.isna(actual.group_3.iloc[0])
    assert pd.isna(actual.top_bottom.iloc[0])
    assert actual.group_3.iloc[1] == .055
    assert actual.label_assets.iloc[0] == 5
    assert actual.turnover.iloc[1] == 0


def test_insufficient_cross_section_is_missing_not_zero():
    index = pd.date_range('2023-01-01', periods=2, tz='UTC')
    scores = pd.DataFrame([[1, 2, 3], [1, np.nan, np.nan]], index=index)
    actual = daily_diagnostics(scores, scores*.01, min_assets=3, groups=3)
    assert np.isclose(actual.ic.iloc[0], 1)
    assert pd.isna(actual.ic.iloc[1])
    assert pd.isna(actual.group_1.iloc[1])
    assert pd.isna(actual.turnover.iloc[1])


def test_ties_not_split_into_artificial_top_bottom_spread():
    index = pd.date_range('2023-01-01', periods=1, tz='UTC')
    scores = pd.DataFrame([[1.]*6], index=index)
    labels = pd.DataFrame([[1, 2, 3, 4, 5, 6]], index=index)
    actual = daily_diagnostics(scores, labels, min_assets=6, groups=3)
    assert pd.isna(actual.ic.iloc[0])
    assert pd.isna(actual.top_bottom.iloc[0])
    assert train_direction(actual) == 0
