import numpy as np
import pandas as pd
import pytest

from factorlab.models.base import ModelInputError, TrainingRequest
from factorlab.models.ridge import RidgeResearchModel
from factorlab.models.factory import FeatureRef, ModelSpec, validate_spec, create_model


def inputs():
    index = pd.MultiIndex.from_product([pd.date_range('2020-01-01', periods=6), ['A']], names=['date', 'symbol'])
    return pd.DataFrame({'x': np.arange(6.)}, index=index), pd.Series([0., 1., 2., 3., 4., 30.], index=index)


def test_generic_weights_mean_one_preserve_alpha_and_validation():
    X, y = inputs()
    weights = pd.Series([1., 2., 1., 2., 1., 2.], index=X.index)
    first, second = RidgeResearchModel(feature_names=['x']), RidgeResearchModel(feature_names=['x'])
    result = first.train(TrainingRequest(X, y, sample_weight=weights, validation=(X, y)))
    second.train(TrainingRequest(X, y, sample_weight=weights * 9))
    np.testing.assert_allclose(first.predict(X), second.predict(X), atol=1e-12)
    assert result.status == 'succeeded'
    assert result.available_at == result.training_completed_at
    assert 'validation' in result.losses


def test_failed_attempt_never_publishes_previous_fit():
    X, y = inputs()
    model = RidgeResearchModel(feature_names=['x']).fit(X, y)
    expected = model.predict(X)
    with pytest.raises(ModelInputError):
        model.train(TrainingRequest(X, y * np.nan))
    assert model.training_result_.status == 'failed'
    assert model.training_result_.available_at is None
    np.testing.assert_array_equal(expected, model.predict(X))


def test_mature_labels_and_weight_alignment_rejected_before_fit():
    X, y = inputs()
    model = RidgeResearchModel(feature_names=['x'])
    with pytest.raises(ModelInputError, match='mature'):
        model.train(TrainingRequest(X, y, decision_cutoff='2020-02-01',
            label_exit_dates=pd.Series(pd.Timestamp('2020-03-01'), index=X.index)))
    with pytest.raises(ModelInputError, match='indexes'):
        model.train(TrainingRequest(X, y, sample_weight=y.iloc[::-1]))
    assert not model.is_fitted


def test_versioned_training_options_do_not_expand_legacy_identity():
    features = (FeatureRef.legacy('x'),)
    current = ModelSpec('ridge', 'training-v1', {'preprocessing': 'external', 'solver': 'svd'}, features, 7, 1, 'research_v2')
    model = create_model(validate_spec(current))
    assert model.preprocessing == 'external'
    with pytest.raises(ModelInputError, match='unknown parameters'):
        validate_spec(ModelSpec('ridge', 'legacy-v1', {'preprocessing': 'external'}, features, 7, 1, 'research_v2'))
