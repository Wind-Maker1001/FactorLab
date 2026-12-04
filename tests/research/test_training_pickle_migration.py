"""Trusted legacy pickle state retains its pre-training-v1 prediction semantics."""
import numpy as np
import pandas as pd
import pytest

from factorlab.models.ridge import RidgeResearchModel
from factorlab.models.lightgbm import LightGBMResearchModel
from factorlab.models.xgboost import XGBoostResearchModel


@pytest.mark.parametrize('cls,removed', [
    (RidgeResearchModel, ('preprocessing', 'solver')),
    (LightGBMResearchModel, ('preprocessing', 'deterministic', 'force_col_wise')),
    (XGBoostResearchModel, ('preprocessing', 'best_iteration_', 'evals_result_')),
])
def test_trusted_pre_training_state_prediction_roundtrip(cls, removed, tmp_path):
    X = pd.DataFrame({'x': [0., 1., np.nan, 3., 4., 5.]})
    y = pd.Series([0., 1., 2., 3., 4., 5.])
    kwargs = {} if cls is RidgeResearchModel else {'n_estimators': 3}
    model = cls(feature_names=['x'], **kwargs).fit(X, y)
    expected = model.predict(X)
    for name in removed:
        delattr(model, name)
    path = tmp_path / 'legacy.pkl'
    model.save(path)
    restored = cls.load(path)
    pd.testing.assert_series_equal(expected, restored.predict(X))
