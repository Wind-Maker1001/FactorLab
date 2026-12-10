"""Synthetic external-matrix worker contracts without a Qlib dependency."""
import json

import numpy as np
import pandas as pd
import pytest
from sklearn.linear_model import Ridge

from factorlab.dataset.identity import file_hash, json_hash
from factorlab.research.model_benchmark.exchange import write_bundle
from factorlab.research.model_benchmark.worker import run_model


@pytest.fixture
def arm(tmp_path):
    protocol = dict(
        status='IMPLEMENTATION_FROZEN_FINANCIAL_PENDING',
        admission=dict(implementation_test='FROZEN_2026_12_04_BEFORE_NEW_TEST_EXECUTION'),
        features=['MOM20', 'MOM60', 'VOL20', 'PRICE_MA20'],
        factor_score_weights=dict(MOM20=1.0),
        models=dict(
            ridge=dict(alpha=100.0, fit_intercept=True, solver='auto',
                       tolerance=0.0001, max_iter=10000, preprocessing='external'),
            lightgbm=dict(num_boost_round=60, early_stopping_rounds=10,
                          learning_rate=0.05, max_depth=5, num_leaves=15,
                          min_child_samples=40, deterministic=True,
                          force_col_wise=True, threads=2)),
        seeds=[20261203, 20261204, 20261205], primary_seed=20261203)
    rng = np.random.default_rng(91)
    frames = {}
    for role, year in [('train', 2020), ('valid', 2021), ('test', 2022)]:
        x = rng.normal(size=(80, 4))
        frame = pd.DataFrame(x, columns=protocol['features'])
        frame['date'] = np.repeat(pd.date_range(f'{year}-01-01', periods=20).strftime('%Y-%m-%d'), 4)
        frame['symbol'] = ['A', 'B', 'C', 'D'] * 20
        frame['label'] = x @ np.array([0.8, -0.3, 0.1, 0.2])
        frame['economic_label'] = frame.label / 100
        frame['sample_weight'] = 1.0
        frames[role] = frame
    bundle = tmp_path / 'bundle'
    write_bundle(bundle, frames, protocol['features'], identity={
        'protocol_id': json_hash(protocol), 'feature_id': 'synthetic-features', 'fold': 2022})
    return bundle, protocol, frames


def test_ridge_external_matrix_checkpoint_and_real_availability(arm, tmp_path):
    bundle, protocol, frames = arm
    output = tmp_path / 'ridge'
    summary = run_model(bundle, protocol, 'fl', 'ridge', 20261203, output)
    expected = Ridge(alpha=100, fit_intercept=True).fit(frames['train'][protocol['features']], frames['train'].label)
    prediction = pd.read_csv(output / 'test_predictions.csv')
    np.testing.assert_allclose(prediction.score, expected.predict(frames['test'][protocol['features']]))
    assert prediction.prediction_at.tolist() == frames['test'].date.tolist()
    assert pd.Timestamp(summary['trained_at']).tzinfo is not None
    assert pd.to_datetime(prediction.prediction_available_at).min() >= pd.Timestamp(summary['trained_at'])
    assert summary['checkpoint']['sha256'] == file_hash(output / 'coefficients.npz')
    with np.load(output / 'coefficients.npz', allow_pickle=False) as checkpoint:
        np.testing.assert_allclose(checkpoint['coefficients'], expected.coef_)
    assert set(summary['mse']) == {'train', 'valid', 'test'}
    assert summary['peak_python_allocation_bytes'] > 0
    assert run_model(bundle, protocol, 'fl', 'ridge', 20261203, output) == summary
    with pytest.raises(ValueError, match='result identity'):
        run_model(bundle, protocol, 'fl', 'ridge', 20261204, output)
    (output / 'predictions.csv').write_text('altered')
    with pytest.raises(ValueError, match='artifact identity'):
        run_model(bundle, protocol, 'fl', 'ridge', 20261203, output)


def test_factor_score_is_training_standardized_momentum_and_roles_are_explicit(arm, tmp_path):
    bundle, protocol, frames = arm
    summary = run_model(bundle, protocol, 'fl', 'factor_score', 20261203, tmp_path / 'factor', roles=['valid'])
    prediction = pd.read_csv(tmp_path / 'factor/valid_predictions.csv')
    np.testing.assert_allclose(prediction.score, frames['valid'].MOM20)
    assert set(summary['predictions']) == {'valid'}
    assert not (tmp_path / 'factor/test_predictions.csv').exists()


def test_nonuniform_weights_and_protocol_mismatch_fail_before_fit(arm, tmp_path):
    bundle, protocol, frames = arm
    with pytest.raises(ValueError, match='Seed must belong'):
        run_model(bundle, protocol, 'fl', 'ridge', 42, tmp_path / 'seed')
    unfrozen = dict(protocol, status='DRAFT')
    with pytest.raises(ValueError, match='Frozen implementation admission'):
        run_model(bundle, unfrozen, 'fl', 'ridge', 20261203, tmp_path / 'draft')
    changed = dict(protocol, primary_seed=3)
    with pytest.raises(ValueError, match='protocol identity'):
        run_model(bundle, changed, 'fl', 'ridge', 20261203, tmp_path / 'mismatch')
    frames['train'].loc[0, 'sample_weight'] = 2
    weighted = tmp_path / 'weighted'
    write_bundle(weighted, frames, protocol['features'], identity={
        'protocol_id': json_hash(protocol), 'feature_id': 'synthetic'})
    with pytest.raises(ValueError, match='uniform-one'):
        run_model(weighted, protocol, 'fl', 'ridge', 20261203, tmp_path / 'weights')


def test_lightgbm_records_validation_history_and_text_checkpoint(arm, tmp_path):
    bundle, protocol, _ = arm
    output = tmp_path / 'lgb'
    summary = run_model(bundle, protocol, 'fl', 'lightgbm', 20261203, output)
    assert len(summary['evals_history']) == 2
    assert summary['best_iteration'] > 0
    assert (output / 'model.txt').read_text().startswith('tree')
    assert np.isfinite(pd.read_csv(output / 'test_predictions.csv').score).all()
