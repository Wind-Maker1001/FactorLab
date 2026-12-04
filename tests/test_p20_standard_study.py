"""Frozen standard-study matrix and executable preprocessing contracts."""
from pathlib import Path
import json
import numpy as np
import pandas as pd
import pytest
from factorlab.dataset.identity import seal, IDENTITY_ATTR, file_hash, json_hash
from factorlab.dataset.preprocessing import TrainFittedPreprocessor
from factorlab.models.base import TrainingRequest, ModelInputError
from factorlab.models.neural import MLPResearchModel
from factorlab.models.factory import create_model, validate_spec
from factorlab.research.model_benchmark.standard import load_protocol, ensemble_definition
from factorlab.research.model_benchmark.standard_worker import model_spec
from factorlab.research.model_benchmark.standard_suite import task_matrix

ROOT = Path(__file__).resolve().parents[1]
PROTOCOL = ROOT / 'configs/research/p20_r01_standard.json'


def test_frozen_matrix_and_public_constructors():
    protocol = load_protocol(PROTOCOL)
    tasks = task_matrix(Path('unused'), PROTOCOL)
    assert len(tasks) == 84
    assert len({t['id'] for t in tasks}) == 84
    assert sum(t['parameters']['model'] == 'factor_score' for t in tasks) == 3
    for model in ('factor_score', 'ridge', 'lightgbm', 'xgboost', 'mlp', 'gru'):
        spec = model_spec(protocol, model, ['MOM20'], 20261203)
        assert create_model(validate_spec(spec)) is not None
    for method in ('score', 'zscore', 'rank'):
        definition = ensemble_definition(family='fourfactor', method=method)
        assert len(definition.members) == 5
        assert definition.missing_policy == 'strict'


@pytest.mark.parametrize('sequence', [False, True])
def test_training_forwards_shared_preprocessor_and_reloads(tmp_path, sequence):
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


@pytest.mark.parametrize('model', ['ridge', 'mlp', 'gru'])
def test_synthetic_public_dispatch(tmp_path, model):
    from factorlab.experiments.model_benchmark_workloads import run_model_benchmark, validate_inputs
    protocol = load_protocol(PROTOCOL)
    for name in ('mlp', 'gru'):
        protocol['models'][name]['max_epochs'] = 1
    protocol_path = tmp_path / 'protocol.json'
    protocol_path.write_text(json.dumps(protocol))
    family = tmp_path / 'fourfactor'
    fold = family / '2023'
    fold.mkdir(parents=True)
    dates = pd.date_range('2020-01-01', periods=12)
    data = pd.DataFrame({'date': np.repeat(dates, 2), 'symbol': ['A', 'B'] * 12,
        'exit_date': np.repeat(dates + pd.Timedelta(days=1), 2),
        'label': [-1., 1.] * 12, 'economic_label': [-.01, .01] * 12,
        'MOM20': np.arange(24, dtype=float)})
    data.to_parquet(family / 'panel.parquet', index=False)
    partitions = {role: {'start': str(dates[a].date()), 'end': str(dates[b].date()), 'rows': (b-a+1)*2}
                  for role, a, b in [('train', 0, 4), ('valid', 5, 7), ('test', 8, 11)]}
    manifest = {'schema': 'P20_STANDARD_PANEL_V1', 'family': 'fourfactor', 'year': 2023,
        'features': ['MOM20'], 'protocol_id': json_hash(protocol),
        'dataset_identity': seal({'synthetic': True}), 'panel_sha256': file_hash(family / 'panel.parquet'),
        'partitions': partitions, 'calendar': [str(d.date()) for d in dates],
        'decision_cutoff': str(dates[8].date()), 'mature_label_boundary': str(dates[8].date())}
    marker = fold / 'manifest.json'
    marker.write_text(json.dumps(manifest))
    inputs = {'definition': protocol_path, 'data': marker, 'data_panel': family / 'panel.parquet'}
    validate_inputs(inputs)
    result = run_model_benchmark(inputs, tmp_path / 'out', framework='standard', model=model, seed=20261203)
    assert result['training_result']['status'] == 'succeeded'
    predictions = pd.read_csv(tmp_path / 'out/model/test_predictions.csv')
    assert len(predictions) == 8
    assert np.isfinite(predictions.score).all()
