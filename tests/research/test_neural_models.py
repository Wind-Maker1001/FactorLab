"""Small CPU contracts for optional neural models."""
import importlib
import json
import subprocess
import sys
import zipfile

import numpy as np
import pandas as pd
import pytest

from factorlab.models.base import ModelInputError, ModelNotFittedError
from factorlab.models.neural import GRUResearchModel, MLPResearchModel


def _data():
    rng = np.random.default_rng(12)
    X = pd.DataFrame(rng.normal(size=(19, 2)), columns=["a", "b"])
    y = pd.Series(0.5 * X.a - X.b, index=X.index)
    X.loc[2, "a"] = np.nan
    return X, y


def _batch():
    from factorlab.dataset.sampling import InputBatch
    dates = pd.date_range("2024-01-01", periods=7).to_numpy()
    history = np.stack([dates[i:i + 3] for i in range(5)])
    values = np.stack([np.arange(i, i + 3, dtype=float)[:, None] for i in range(5)])
    keys = pd.MultiIndex.from_arrays([dates[2:], ["A"] * 5], names=["date", "symbol"])
    return InputBatch(values, np.isfinite(values), keys, history, "train")


def test_import_does_not_load_torch():
    from pathlib import Path
    source = str(Path(__file__).resolve().parents[2] / "src")
    process = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]); import factorlab.models.neural; assert 'torch' not in sys.modules", source], capture_output=True, text=True)
    assert process.returncode == 0, process.stderr


@pytest.fixture(autouse=True)
def _optional_torch(request):
    if request.node.name != "test_import_does_not_load_torch":
        pytest.importorskip("torch")


def test_mlp_train_only_stats_order_batching_and_roundtrip(tmp_path):
    X, y = _data()
    model = MLPResearchModel(["a", "b"], max_epochs=3, batch_size=7, hidden_layers=(5,), seed=3)
    model.fit(X, y, sample_weight=np.arange(1, 20))
    np.testing.assert_allclose(model._stats.means, X.mean())
    prediction = model.predict(X, batch_size=4)
    np.testing.assert_allclose(prediction, model.predict(X[["b", "a"]], batch_size=19), atol=1e-6)
    assert prediction.index.equals(X.index)
    path = tmp_path / "model.bin"
    model.save(path)
    loaded = MLPResearchModel.load(path)
    np.testing.assert_array_equal(prediction, loaded.predict(X, batch_size=4))
    with zipfile.ZipFile(path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
    assert manifest["preprocessing"]["observation_weighting"] == "rows"
    assert "torch" in manifest["dependencies"]


def test_gru_deduplicates_history_and_resets_hidden_state(tmp_path):
    batch = _batch()
    target = pd.Series(np.arange(5, dtype=float), index=batch.keys)
    model = GRUResearchModel(["a"], sequence_length=3, hidden_size=3, max_epochs=2, batch_size=2)
    model.fit(batch, target)
    # Overlapping windows expose seven unique observations, not fifteen rows.
    assert model._stats.means == (3.0,)
    np.testing.assert_allclose(model._stats.scales, (np.arange(7).std(),))
    prediction = model.predict(batch, batch_size=1)
    np.testing.assert_allclose(prediction, model.predict(batch, batch_size=5), atol=1e-6)
    path = tmp_path / "gru.zip"
    model.save(path)
    np.testing.assert_array_equal(prediction, GRUResearchModel.load(path).predict(batch, batch_size=1))


def test_weighted_evaluation_uses_every_sample():
    X, y = _data()
    weights = np.arange(1, len(X) + 1, dtype=float)
    model = MLPResearchModel(["a", "b"], max_epochs=1, batch_size=7, dropout=0)
    model.fit(X, y, sample_weight=weights, validation=(X, y), validation_sample_weight=weights)
    expected = np.average((model.predict(X).to_numpy() - y.to_numpy()) ** 2, weights=weights)
    assert model.evals_result["train"][-1] == pytest.approx(expected, rel=1e-6)
    assert model.evals_result["validation"][-1] == pytest.approx(expected, rel=1e-6)


def test_early_stopping_restores_best_state_and_fit_is_atomic(monkeypatch):
    X, y = _data()
    model = MLPResearchModel(["a", "b"], max_epochs=8, batch_size=7, dropout=0)
    # A no-op optimizer makes validation plateau exactly after the first epoch.
    torch = importlib.import_module("torch")
    monkeypatch.setattr(torch.optim.Adam, "step", lambda self: None)
    model.fit(X, y, validation=(X, y), early_stopping_rounds=1)
    assert model.best_epoch == 1
    assert len(model.evals_result["validation"]) == 2
    old = model.predict(X)
    history = model.evals_result
    history["train"].append(42)
    assert len(model.evals_result["train"]) == 2
    with pytest.raises(ModelInputError):
        model.fit(X, y, sample_weight=np.zeros(len(X)))
    pd.testing.assert_series_equal(model.predict(X), old)
    other = MLPResearchModel(["a", "b"])
    assert not other.is_fitted
    with pytest.raises(ModelNotFittedError):
        other.predict(X)


@pytest.mark.parametrize("infinity", [np.inf, -np.inf])
def test_mlp_rejects_infinity_without_changing_fitted_state(infinity):
    X, y = _data()
    model = MLPResearchModel(["a", "b"], max_epochs=2).fit(X, y, validation=(X, y))
    before = model.predict(X)
    stats, epoch, history = model._stats, model.best_epoch, model.evals_result
    invalid = X.copy()
    invalid.loc[0, "a"] = infinity
    for training, validation in ((invalid, (X, y)), (X, (invalid, y))):
        with pytest.raises(ModelInputError):
            model.fit(training, y, validation=validation)
        assert model._stats is stats
        assert model.best_epoch == epoch
        assert model.evals_result == history
        pd.testing.assert_series_equal(model.predict(X), before)
    with pytest.raises(ModelInputError):
        model.predict(invalid)
    fresh = MLPResearchModel(["a", "b"], max_epochs=1)
    with pytest.raises(ModelInputError):
        fresh.fit(invalid, y)
    assert not fresh.is_fitted
    assert epoch == np.argmin(history["validation"]) + 1
    assert len(history["validation"]) == 2
    assert np.isfinite(before).all()


def test_failed_training_preserves_old_fitted_state(monkeypatch):
    X, y = _data()
    model = MLPResearchModel(["a", "b"], max_epochs=1).fit(X, y)
    old = model.predict(X)
    torch = importlib.import_module("torch")
    def fail(self):
        raise RuntimeError("training interrupted")
    monkeypatch.setattr(torch.optim.Adam, "step", fail)
    with pytest.raises(RuntimeError, match="interrupted"):
        model.fit(X, y)
    pd.testing.assert_series_equal(old, model.predict(X))


@pytest.mark.parametrize('sequence', [False, True])
def test_training_forwards_shared_preprocessor_and_reloads(tmp_path, sequence):
    from factorlab.dataset.identity import seal, IDENTITY_ATTR
    from factorlab.dataset.preprocessing import TrainFittedPreprocessor
    from factorlab.models.base import TrainingRequest
    dataset = pd.DataFrame(dict(date=pd.date_range('2020-01-01', periods=6), symbol='A',
        exit_date=pd.date_range('2020-01-02', periods=6), x=[1., 2., np.nan, 4., 8., 16.]))
    dataset.attrs[IDENTITY_ATTR] = seal({'dataset': 'test'})
    processor = TrainFittedPreprocessor.fit(dataset, role='train', training_keys=dataset.iloc[:4][['date', 'symbol']],
        features=['x'], decision_cutoff='2020-02-01', mature_label_boundary='2020-01-31')
    X = dataset[['x']]
    y = pd.Series(np.arange(6, dtype=float), index=X.index)
    model_class = MLPResearchModel
    options = {}
    if sequence:
        from factorlab.models.neural import GRUResearchModel
        from factorlab.dataset.sampling import HistorySampler
        from factorlab.dataset.preprocessing import SequenceFittedPreprocessor
        from factorlab.models.factory import FeatureRequirement
        model_class = GRUResearchModel
        options = {'sequence_length': 2}
        requirement = FeatureRequirement(('x',), 'train_mean', 'reject', True,
            dtype='float32', representation='sequence', sequence_length=2)
        X = HistorySampler(dataset, calendar=dataset.date, requirement=requirement).sample(
            pd.MultiIndex.from_frame(dataset[['date', 'symbol']]), role='train')
        processor = SequenceFittedPreprocessor.fit((X,), dataset_identity=dataset.attrs[IDENTITY_ATTR],
            training_keys=dataset[['date', 'symbol', 'exit_date']], features=['x'],
            decision_cutoff='2020-02-01', mature_label_boundary='2020-01-31')
        y.index = X.keys
    model = model_class(['x'], max_epochs=1, batch_size=3, **options)
    result = model.train(TrainingRequest(X, y, preprocessor=processor,
        preprocessing_state=processor.to_state(), input_layout='sequence' if sequence else 'tabular'))
    assert result.status == 'succeeded'
    assert model.fitted_preprocessing_state['means'] == processor.means
    assert model.fitted_preprocessing_state['scales'] == processor.scales
    assert model.training_context_['preprocessing_state'] == processor.to_state()
    path = tmp_path / 'model.pkl'
    model.save(path)
    restored = model_class.load(path)
    np.testing.assert_allclose(model.predict(X), restored.predict(X))
    with pytest.raises(ModelInputError, match='differs'):
        MLPResearchModel(['x'], max_epochs=1).train(TrainingRequest(X, y,
            preprocessor=processor, preprocessing_state={}))

