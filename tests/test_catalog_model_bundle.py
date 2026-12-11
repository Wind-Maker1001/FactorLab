"""Synthetic coverage for explicitly supplied forward model catalogs."""
from pathlib import Path
import tempfile
import unittest

import pandas as pd

from factorlab.models.base import ResearchModel, TrainingRequest
from factorlab.models.factory import (
    FeatureRef, ModelSpec, ModelRegistration, ModelCatalogSnapshot,
    create_model, validate_spec,
)
from factorlab.forward.model_bundle import (
    freeze_trained_model, save_model_bundle, load_model_bundle,
    BundleIntegrityError, ModelBundleError, BundleExistsError,
)


class OffsetModel(ResearchModel):
    def __init__(self, spec):
        self.feature_names = tuple(ref.column for ref in spec.features)
        self.offset = spec.parameters['offset']
        self._fitted = False

    @property
    def is_fitted(self):
        return self._fitted

    def fit(self, X, y):
        self.mean = float(y.mean())
        self._fitted = True
        return self

    def predict(self, X):
        return pd.Series(self.mean + self.offset, index=X.index)


def build_offset(spec):
    return OffsetModel(spec)


class CatalogBundleTests(unittest.TestCase):
    def setUp(self):
        registration = ModelRegistration('offset', '1', {'offset': 0.5}, build_offset)
        self.catalog = ModelCatalogSnapshot({('offset', '1'): registration})
        self.spec = ModelSpec('offset', '1', {'offset': 0.5},
                              (FeatureRef.legacy('x'),), 7, 1, 'research_v2')
        self.X = pd.DataFrame({'x': [1., 2., 3.]})
        self.model = create_model(validate_spec(self.spec, self.catalog), self.catalog)
        self.model.train(TrainingRequest(self.X, pd.Series([2., 3., 4.])))

    def freeze(self, **changes):
        args = dict(model_name='offset', params={'offset': 0.5}, feature_names=['x'],
                    target='y', training_asof='2025-01-05',
                    training_window=['2025-01-01', '2025-01-03'],
                    max_label_exit_date='2025-01-04', training_rows=3, seed=7,
                    model_spec=self.spec, catalog=self.catalog)
        args.update(changes)
        return freeze_trained_model(self.model, **args)

    def save(self, fit, root):
        return save_model_bundle(fit, root, model_version='v1',
            source_dataset_sha256='a'*64, source_sha256='b'*64,
            universe_version='c'*64, research_contract_sha256='d'*64,
            git_commit='e'*40, catalog=self.catalog)

    def test_roundtrip_and_immutable_publication(self):
        fit = self.freeze()
        with tempfile.TemporaryDirectory() as directory:
            bundle = self.save(fit, Path(directory))
            loaded = load_model_bundle(bundle.path, catalog=self.catalog)
            pd.testing.assert_series_equal(self.model.predict(self.X), loaded.predict(self.X))
            self.assertEqual(loaded.metadata['bundle_format_version'], 4)
            self.assertEqual(loaded.metadata['model_spec']['implementation_version'], '1')
            self.assertEqual(loaded.metadata['feature_requirement']['ordered_columns'], ['x'])
            with self.assertRaises(BundleExistsError):
                self.save(fit, Path(directory))
            with self.assertRaises(BundleIntegrityError):
                load_model_bundle(bundle.path)

    def test_reject_parameter_and_maturity_mismatch(self):
        self.model.offset = 2
        with self.assertRaises(ModelBundleError):
            self.freeze()
        self.model.offset = 0.5
        with self.assertRaises(ModelBundleError):
            self.freeze(max_label_exit_date='2025-01-06')

    def test_mutation_and_corruption_are_rejected(self):
        fit = self.freeze()
        self.model.mean += 1
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ModelBundleError):
                self.save(fit, Path(directory))
        self.model.mean -= 1
        fit = self.freeze()
        with tempfile.TemporaryDirectory() as directory:
            bundle = self.save(fit, Path(directory))
            artifact = bundle.path / 'model.zip'
            artifact.write_bytes(artifact.read_bytes() + b'changed')
            with self.assertRaises(BundleIntegrityError):
                load_model_bundle(bundle.path, catalog=self.catalog)


if __name__ == '__main__':
    unittest.main()
