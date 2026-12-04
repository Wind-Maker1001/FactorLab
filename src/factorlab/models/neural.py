"""Optional, lazy-loaded PyTorch research regressors.

Inputs are finite-training-standardized values concatenated with observation
masks (2F channels). Direct fits retain immutable local statistics, without
claiming a governed dataset identity or label-maturity boundary.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
import copy
import io
import json
import os
from pathlib import Path
import zipfile

import numpy as np
import pandas as pd

from .base import ResearchModel, ModelInputError, ModelNotFittedError, validate_target


def _torch():
    import torch
    return torch


def _positive(value, name):
    if type(value) is not int or value < 1:
        raise ModelInputError(f"{name} must be a positive integer")
    return value


@dataclass(frozen=True)
class _Statistics:
    means: tuple
    scales: tuple

    def transform(self, values, mask):
        standardized = np.where(mask, (values - self.means) / self.scales, 0.0)
        return np.concatenate((standardized, mask.astype(float)), axis=-1).astype(np.float32)


def _statistics(values, mask):
    columns = []
    for feature in range(values.shape[-1]):
        observed = mask[..., feature]
        column = values[..., feature][observed]
        if not len(column):
            raise ModelInputError("All-missing training features are rejected")
        columns.append(column)
    means = tuple(float(column.mean()) for column in columns)
    scales = tuple(float(column.std()) or 1.0 for column in columns)
    if not np.isfinite(means).all() or not np.isfinite(scales).all():
        raise ModelInputError("Training statistics must be finite")
    return _Statistics(means, scales)


class _NeuralResearchModel(ResearchModel):
    training_supported_options = frozenset({"sample_weight", "validation", "validation_sample_weight", "early_stopping_rounds"})
    _sequence = False

    def __init__(self, feature_names, *, hidden_layers=(32, 16), hidden_size=16,
                 num_layers=1, sequence_length=20, dropout=0.1, learning_rate=0.001,
                 seed=0, random_seed=None, n_jobs=1, device="cpu", max_epochs=30, batch_size=256):
        self.feature_names = tuple(feature_names)
        if not self.feature_names or len(set(self.feature_names)) != len(self.feature_names) or any(not isinstance(x, str) for x in self.feature_names):
            raise ModelInputError("Unique ordered feature_names required")
        self.hidden_layers = tuple(_positive(x, "hidden layer") for x in hidden_layers)
        self.hidden_size = _positive(hidden_size, "hidden_size")
        self.num_layers = _positive(num_layers, "num_layers")
        self.sequence_length = _positive(sequence_length, "sequence_length")
        self.max_epochs = _positive(max_epochs, "max_epochs")
        self.batch_size = _positive(batch_size, "batch_size")
        self.n_jobs = _positive(n_jobs, "n_jobs")
        if not 0 <= dropout < 1 or not np.isfinite(learning_rate) or learning_rate <= 0:
            raise ModelInputError("Invalid dropout or learning_rate")
        self.dropout, self.learning_rate = float(dropout), float(learning_rate)
        resolved_seed = seed if random_seed is None else random_seed
        if type(resolved_seed) is not int or resolved_seed < 0:
            raise ModelInputError("Seed must be a nonnegative integer")
        self.seed, self.device = resolved_seed, str(device)
        self._model = None
        self._stats = None
        self._best_epoch = None
        self._evals_result = {}

    @property
    def is_fitted(self):
        return self._model is not None

    @property
    def best_epoch(self):
        return self._best_epoch

    @property
    def best_iteration_(self):
        return self._best_epoch

    @property
    def evals_result_(self):
        return self.evals_result

    @property
    def requested_feature_names(self):
        return self.feature_names

    @property
    def random_seed(self):
        return self.seed

    @property
    def fitted_preprocessing_state(self):
        return {"features": self.feature_names, "means": self._stats.means,
                "scales": self._stats.scales,
                "policy": "finite_population_std_constant_unit_zero_plus_mask",
                "observation_weighting": "unique_date_symbol_feature" if self._sequence else "rows"}

    @property
    def evals_result(self):
        return copy.deepcopy(self._evals_result)

    def _raw(self, X):
        if self._sequence:
            from factorlab.dataset.sampling import InputBatch
            if not isinstance(X, InputBatch):
                raise ModelInputError("GRU requires an InputBatch")
            values = np.asarray(X.values, dtype=float)
            if values.ndim != 3 or values.shape[1:] != (self.sequence_length, len(self.feature_names)) or not len(values):
                raise ModelInputError("Expected nonempty [B,T,F] InputBatch")
            mask = np.asarray(X.mask)
            if mask.dtype != bool or mask.shape != values.shape or len(X.keys) != len(values) or X.history_dates.shape != values.shape[:2]:
                raise ModelInputError("Invalid sequence mask or metadata shape")
            if np.any(mask & ~np.isfinite(values)) or np.any(mask & np.isnat(X.history_dates)[:, :, None]):
                raise ModelInputError("Visible observations must be finite and dated")
            return values, mask, X.keys
        if not isinstance(X, pd.DataFrame) or X.empty or X.columns.has_duplicates:
            raise ModelInputError("Nonempty DataFrame with unique columns required")
        if any(name not in X for name in self.feature_names):
            raise ModelInputError("Missing required features")
        selected = X.loc[:, self.feature_names]
        if any(pd.api.types.is_bool_dtype(dtype) or not pd.api.types.is_numeric_dtype(dtype) for dtype in selected.dtypes) or np.iscomplexobj(selected.to_numpy()):
            raise ModelInputError("Real numeric features required")
        values = selected.to_numpy(dtype=float, copy=True)
        return values, np.isfinite(values), X.index

    def _network(self):
        torch = _torch()
        nn = torch.nn
        width = 2 * len(self.feature_names)
        if self._sequence:
            class SequenceNetwork(nn.Module):
                def __init__(inner):
                    super().__init__()
                    inner.gru = nn.GRU(width, self.hidden_size, self.num_layers, batch_first=True,
                                       dropout=self.dropout if self.num_layers > 1 else 0.0)
                    inner.head = nn.Sequential(nn.ReLU(), nn.Dropout(self.dropout), nn.Linear(self.hidden_size, 1))

                def forward(inner, inputs):
                    output, _ = inner.gru(inputs)
                    return inner.head(output[:, -1]).squeeze(-1)
            return SequenceNetwork()
        layers = []
        for size in self.hidden_layers:
            layers.extend([nn.Linear(width, size), nn.ReLU(), nn.Dropout(self.dropout)])
            width = size
        layers.append(nn.Linear(width, 1))
        return nn.Sequential(*layers, nn.Flatten(0))

    @staticmethod
    def _weights(weight, index):
        if isinstance(weight, pd.Series) and not weight.index.equals(index):
            raise ModelInputError("Sample weight index must match inputs")
        values = np.ones(len(index)) if weight is None else np.asarray(weight, dtype=float)
        if values.shape != (len(index),) or not np.isfinite(values).all() or (values < 0).any() or values.sum() <= 0:
            raise ModelInputError("Finite nonnegative sample weights with positive total required")
        return values / values.mean()

    def fit(self, X, y=None, *, sample_weight=None, validation=None,
            validation_sample_weight=None, early_stopping_rounds=None, preprocessor=None):
        if early_stopping_rounds is not None:
            _positive(early_stopping_rounds, "early_stopping_rounds")
            if validation is None:
                raise ModelInputError("Early stopping requires validation")
        if validation is None and validation_sample_weight is not None:
            raise ModelInputError("Validation weights require validation")
        values, mask, index = self._raw(X)
        if self._sequence and X.role != "train":
            raise ModelInputError("GRU fitting requires role=train")
        if preprocessor is not None:
            if tuple(preprocessor.features) != self.feature_names:
                raise ModelInputError("Preprocessor features must match model feature order")
            stats = _Statistics(tuple(preprocessor.means), tuple(preprocessor.scales))
            if (len(stats.means) != len(self.feature_names)
                    or len(stats.scales) != len(self.feature_names)
                    or not np.isfinite(stats.means).all()
                    or not np.isfinite(stats.scales).all()
                    or not (np.asarray(stats.scales) > 0).all()):
                raise ModelInputError("Invalid pre-fitted preprocessing statistics")
        elif self._sequence:
            from factorlab.dataset.preprocessing import SequenceFittedPreprocessor
            processor = SequenceFittedPreprocessor.fit_batch(X, features=self.feature_names)
            stats = _Statistics(tuple(processor.means), tuple(processor.scales))
        else:
            stats = _statistics(values, mask)
        targets = validate_target(y, pd.DataFrame(index=index))
        weights = self._weights(sample_weight, index)
        arrays = [(stats.transform(values, mask), targets, weights)]
        if validation is not None:
            vx, vy = validation
            vv, vm, vi = self._raw(vx)
            arrays.append((stats.transform(vv, vm), validate_target(vy, pd.DataFrame(index=vi)), self._weights(validation_sample_weight, vi)))
        torch = _torch()
        previous_threads = torch.get_num_threads()
        try:
            torch.set_num_threads(self.n_jobs)
            devices = [] if torch.device(self.device).type == "cpu" else [torch.device(self.device).index or 0]
            with torch.random.fork_rng(devices=devices):
                torch.manual_seed(self.seed)
                model = self._network().to(self.device)
                optimizer = torch.optim.Adam(model.parameters(), lr=self.learning_rate)
                tensors = [tuple(torch.as_tensor(a, dtype=torch.float32, device="cpu") for a in group) for group in arrays]
                generator = np.random.default_rng(self.seed)
                history = {"train": []}
                if validation is not None:
                    history["validation"] = []
                best_loss, best_state, best_epoch, stale = float("inf"), None, None, 0
                for epoch in range(1, self.max_epochs + 1):
                    model.train()
                    tx, ty, tw = tensors[0]
                    order = generator.permutation(len(tx))
                    for start in range(0, len(order), self.batch_size):
                        rows = torch.as_tensor(order[start:start + self.batch_size], device="cpu")
                        bx, by, bw = (a[rows].to(self.device) for a in (tx, ty, tw))
                        optimizer.zero_grad()
                        loss = (((model(bx) - by) ** 2) * bw).sum() / len(rows)
                        if not torch.isfinite(loss):
                            raise ModelInputError("Nonfinite neural training loss")
                        loss.backward()
                        optimizer.step()
                    model.eval()
                    with torch.no_grad():
                        for name, (ex, ey, ew) in zip(history, tensors):
                            total = 0.0
                            for start in range(0, len(ex), self.batch_size):
                                end = start + self.batch_size
                                bx, by, bw = (a[start:end].to(self.device) for a in (ex, ey, ew))
                                total += float((((model(bx) - by) ** 2) * bw).sum().item())
                            value = total / float(ew.sum().item())
                            if not np.isfinite(value):
                                raise ModelInputError("Nonfinite neural evaluation loss")
                            history[name].append(value)
                    monitored = history["validation" if validation is not None else "train"][-1]
                    if monitored < best_loss:
                        best_loss, best_epoch, stale = monitored, epoch, 0
                        best_state = copy.deepcopy(model.state_dict())
                    else:
                        stale += 1
                    if early_stopping_rounds is not None and stale >= early_stopping_rounds:
                        break
                model.load_state_dict(best_state)
                model.eval()
        finally:
            torch.set_num_threads(previous_threads)
        self._model, self._stats = model, stats
        self._best_epoch, self._evals_result = best_epoch, history
        return self

    def predict(self, X, *, batch_size=None):
        if not self.is_fitted:
            raise ModelNotFittedError("Fit the neural model before prediction")
        size = self.batch_size if batch_size is None else _positive(batch_size, "batch_size")
        values, mask, index = self._raw(X)
        inputs = self._stats.transform(values, mask)
        torch = _torch()
        outputs = []
        with torch.no_grad():
            for start in range(0, len(inputs), size):
                tensor = torch.as_tensor(inputs[start:start + size], device=self.device)
                outputs.append(self._model(tensor).cpu().numpy())
        return pd.Series(np.concatenate(outputs), index=index, name="score")

    def save(self, path):
        if not self.is_fitted:
            raise ModelNotFittedError("Cannot save before fit")
        torch = _torch()
        config = {name: getattr(self, name) for name in ("feature_names", "hidden_layers", "hidden_size", "num_layers", "sequence_length", "dropout", "learning_rate", "seed", "n_jobs", "device", "max_epochs", "batch_size")}
        manifest = {"schema": "FACTORLAB_NEURAL_V1", "class": type(self).__name__, "config": config,
                    "dependencies": {"torch": str(torch.__version__), "numpy": np.__version__, "pandas": pd.__version__},
                    "preprocessing": {"means": self._stats.means, "scales": self._stats.scales,
                                      "policy": "finite_population_std_constant_unit_zero_plus_mask",
                                      "observation_weighting": "unique_date_symbol_feature" if self._sequence else "rows"},
                    "best_epoch": self.best_epoch, "evals_result": self.evals_result,
                    "training_context": getattr(self, "training_context_", None),
                    "training_result": asdict(self.training_result_) if hasattr(self, "training_result_") else None}
        buffer = io.BytesIO()
        torch.save({key: value.detach().cpu() for key, value in self._model.state_dict().items()}, buffer)
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + ".tmp")
        try:
            with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("manifest.json", json.dumps(manifest, allow_nan=False))
                archive.writestr("state_dict.pt", buffer.getvalue())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    @classmethod
    def load(cls, path):
        torch = _torch()
        with zipfile.ZipFile(path) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            if manifest["schema"] != "FACTORLAB_NEURAL_V1" or manifest["class"] != cls.__name__:
                raise ModelInputError("Incompatible neural artifact")
            config = manifest["config"]
            config["device"] = "cpu"
            result = cls(**config)
            preprocessing = manifest["preprocessing"]
            means, scales = tuple(preprocessing["means"]), tuple(preprocessing["scales"])
            if len(means) != len(result.feature_names) or len(scales) != len(means) or not np.isfinite(means).all() or not np.isfinite(scales).all() or not (np.asarray(scales) > 0).all():
                raise ModelInputError("Invalid preprocessing state")
            result._stats = _Statistics(means, scales)
            with torch.random.fork_rng(devices=[]):
                result._model = result._network()
            result._model.load_state_dict(torch.load(io.BytesIO(archive.read("state_dict.pt")), map_location="cpu", weights_only=True))
            result._model.eval()
            result._best_epoch = manifest["best_epoch"]
            result._evals_result = manifest["evals_result"]
            if manifest.get("training_context") is not None:
                result.training_context_ = manifest["training_context"]
            if manifest.get("training_result") is not None:
                from .base import TrainingResult
                result.training_result_ = TrainingResult(**manifest["training_result"])
            return result


class MLPResearchModel(_NeuralResearchModel):
    """Feed-forward regressor with train-only finite feature statistics."""


class GRUResearchModel(_NeuralResearchModel):
    """Stateless-window GRU with unique visible historical-observation statistics."""
    _sequence = True
