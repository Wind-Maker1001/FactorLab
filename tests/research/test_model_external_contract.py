"""Native estimator parity on externally prepared model matrices."""

import numpy as np
import pandas as pd
import pytest
from sklearn.linear_model import Ridge

from factorlab.models import LightGBMResearchModel, RidgeResearchModel
from factorlab.models.base import ModelInputError
from factorlab.compute import ComputeConfig


def matrices():
    rng = np.random.default_rng(19)
    X = pd.DataFrame(rng.normal(size=(240, 3)), columns=["a", "b", "c"])
    y = 2 * X.a - X.b + rng.normal(scale=0.05, size=len(X))
    return X.iloc[:160], y.iloc[:160], X.iloc[160:], y.iloc[160:]


def test_external_ridge_matches_weighted_native_fit():
    X, y, valid, _ = matrices()
    weights = pd.Series(np.linspace(0.1, 2, len(X)), index=X.index)
    model = RidgeResearchModel(preprocessing="external", solver="svd").fit(
        X, y, sample_weight=weights
    )
    native = Ridge(alpha=1, solver="svd", tol=1e-4, max_iter=10000,
                   random_state=42).fit(X.to_numpy(), y, sample_weight=weights)
    np.testing.assert_allclose(model.predict(valid), native.predict(valid.to_numpy()))
    assert model.imputer_ is None and model.scaler_ is None
    with pytest.raises(ModelInputError, match="indexes"):
        model.fit(X, y, sample_weight=weights.iloc[::-1])


@pytest.mark.parametrize("model_class", [RidgeResearchModel, LightGBMResearchModel])
def test_external_requires_finite_fit_and_prediction(model_class):
    X, y, valid, _ = matrices()
    model = model_class(preprocessing="external")
    broken = X.copy()
    broken.iloc[0, 0] = np.nan
    with pytest.raises(ModelInputError, match="missing"):
        model.fit(broken, y)
    model.fit(X, y)
    valid = valid.copy()
    valid.iloc[0, 0] = np.inf
    with pytest.raises(ModelInputError, match="infinity"):
        model.predict(valid)


def test_lightgbm_validation_earlystop_matches_native_cpu():
    lgb = pytest.importorskip("lightgbm")
    X, y, valid, valid_y = matrices()
    # Opposite validation relation makes later training improvements detrimental.
    valid_y = -valid_y
    model = LightGBMResearchModel(
        preprocessing="external", n_estimators=100, learning_rate=0.1,
        min_child_samples=5, deterministic=True, force_col_wise=True,
        compute=ComputeConfig(device="cpu"),
    ).fit(X, y, validation=(valid, valid_y), early_stopping_rounds=5)
    native = lgb.LGBMRegressor(**model.estimator_.get_params()).fit(
        X, y, eval_set=[(X, y), (valid, valid_y)], eval_names=["train", "valid"],
        eval_metric="l2", callbacks=[lgb.early_stopping(5, verbose=False)],
    )
    assert 0 < model.best_iteration_ < 100
    assert set(model.evals_result_) == {"train", "valid"}
    assert model.evals_result_ == native.evals_result_
    np.testing.assert_allclose(model.predict(valid), native.predict(valid))
    assert model.imputer_ is None
    assert model.compute_["execution"]["native_method"] == "estimator.fit"


def test_lightgbm_validation_uses_training_imputer_only():
    X, y, valid, valid_y = matrices()
    X = X.copy()
    valid = valid.copy()
    X.iloc[0, 0] = np.nan
    valid.iloc[0, 0] = np.nan
    model = LightGBMResearchModel(n_estimators=8).fit(X, y, validation=(valid, valid_y))
    assert model.imputer_.statistics_[0] == pytest.approx(X.a.median())
    assert len(model.evals_result_["train"]["l2"]) == 8
    assert model.best_iteration_ == 0
    with pytest.raises(ModelInputError, match="requires validation"):
        model.fit(X, y, early_stopping_rounds=3)
    with pytest.raises(ModelInputError, match="indexes"):
        model.fit(X, y, validation=(valid, valid_y.iloc[::-1]))
