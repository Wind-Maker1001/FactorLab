"""Native tree training options, validation isolation and persistence."""

import numpy as np
import pandas as pd
import pytest

from factorlab.compute import ComputeConfig
from factorlab.models.base import ModelInputError
from factorlab.models.lightgbm import LightGBMResearchModel
from factorlab.models.xgboost import XGBoostResearchModel


@pytest.fixture(params=[("lightgbm", LightGBMResearchModel), ("xgboost", XGBoostResearchModel)])
def model_class(request):
    runtime, cls = request.param
    pytest.importorskip(runtime)
    return cls


@pytest.fixture
def data():
    rng = np.random.default_rng(17)
    X = pd.DataFrame(rng.normal(size=(160, 3)), columns=["a", "b", "c"])
    y = pd.Series(3 * X.a - X.b, index=X.index)
    return X.iloc[:100].copy(), y.iloc[:100].copy(), X.iloc[100:].copy(), y.iloc[100:].copy()


def test_weighted_native_validation_and_persistence(model_class, data, tmp_path):
    X, y, valid_X, valid_y = data
    X.iloc[0, 0] = np.nan
    valid_X.iloc[0, 0] = np.nan
    valid_X.iloc[1, 0] = 10000
    weights = pd.Series(np.linspace(0.2, 2, len(X)), index=X.index)
    valid_weights = pd.Series(np.linspace(2, 0.2, len(valid_X)), index=valid_X.index)
    model = model_class(n_estimators=18, learning_rate=0.2)
    model.fit(X, y, sample_weight=weights, validation=(valid_X, valid_y),
              validation_sample_weight=valid_weights)
    np.testing.assert_allclose(model.imputer_.statistics_, X.median().to_numpy())
    assert len(model.evals_result_) == 2
    assert all(len(next(iter(metrics.values()))) == 18 for metrics in model.evals_result_.values())
    valid_values = model.imputer_.transform(valid_X)
    valid_frame = pd.DataFrame(valid_values, index=valid_X.index, columns=X.columns)
    prediction = model.estimator_.predict(valid_frame)
    history = list(model.evals_result_.values())[-1]
    metric, values = next(iter(history.items()))
    expected = np.average((prediction - valid_y.to_numpy()) ** 2, weights=valid_weights)
    if metric == "rmse":
        expected = np.sqrt(expected)
    assert values[-1] == pytest.approx(expected, rel=1e-5)
    path = tmp_path / "tree.pkl"
    model.save(path)
    restored = model_class.load(path)
    assert restored.evals_result_ == model.evals_result_
    assert restored.best_iteration_ == model.best_iteration_
    np.testing.assert_allclose(restored.predict(valid_X), model.predict(valid_X))


def test_external_early_stopping_uses_native_best_iteration(model_class, data, tmp_path):
    X, y, valid_X, valid_y = data
    # Opposite validation signal makes continued boosting worse.
    model = model_class(n_estimators=60, learning_rate=0.3, preprocessing="external",
                        compute=ComputeConfig(device="cpu"))
    model.fit(X, y, validation=(valid_X, -valid_y), early_stopping_rounds=3)
    assert model.imputer_ is None
    assert model.best_iteration_ is not None
    assert len(next(iter(list(model.evals_result_.values())[-1].values()))) < 60
    expected = model.estimator_.predict(valid_X)
    np.testing.assert_allclose(model.predict(valid_X), expected)
    path = tmp_path / "early.pkl"
    model.save(path)
    restored = model_class.load(path)
    np.testing.assert_allclose(restored.predict(valid_X), expected)
    assert restored.best_iteration_ == model.best_iteration_
    invalid = valid_X.copy()
    invalid.iloc[0, 0] = np.nan
    with pytest.raises(ModelInputError, match="missing"):
        model.predict(invalid)


@pytest.mark.parametrize("kind", ["negative", "zero", "nan", "infinite", "reordered", "short"])
@pytest.mark.parametrize("validation_weights", [False, True])
def test_weights_require_alignment_and_positive_finite_mass(model_class, data, kind, validation_weights):
    X, y, valid_X, valid_y = data
    frame = valid_X if validation_weights else X
    weights = pd.Series(1.0, index=frame.index)
    if kind == "negative":
        weights.iloc[0] = -1
    elif kind == "zero":
        weights[:] = 0
    elif kind == "nan":
        weights.iloc[0] = np.nan
    elif kind == "infinite":
        weights.iloc[0] = np.inf
    elif kind == "reordered":
        weights = weights.iloc[::-1]
    else:
        weights = weights.to_numpy()[:-1]
    options = {"validation": (valid_X, valid_y), "validation_sample_weight": weights} if validation_weights else {"sample_weight": weights}
    model = model_class(n_estimators=2)
    with pytest.raises(ModelInputError):
        model.fit(X, y, **options)
    assert not model.is_fitted


def test_training_options_require_validation(model_class, data):
    X, y, _, _ = data
    model = model_class(n_estimators=2)
    with pytest.raises(ModelInputError, match="requires validation"):
        model.fit(X, y, early_stopping_rounds=2)
    with pytest.raises(ModelInputError, match="requires validation"):
        model.fit(X, y, validation_sample_weight=np.ones(len(X)))


def test_training_weights_change_native_fit(model_class, data):
    X, y, _, _ = data
    weights = pd.Series(1.0, index=X.index)
    weights.iloc[:50] = 0
    weighted = model_class(n_estimators=12).fit(X, y, sample_weight=weights)
    plain = model_class(n_estimators=12).fit(X, y)
    assert not np.allclose(weighted.predict(X), plain.predict(X))
    assert plain.evals_result_ == {}
