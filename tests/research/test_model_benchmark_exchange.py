import numpy as np
import pandas as pd
import pytest

from factorlab.research.model_benchmark.exchange import write_bundle, read_bundle, prediction_receipt
from factorlab.research.model_benchmark.diagnostics import daily_prediction_metrics, ordered_scores, compare_predictions


def frames():
    return {role: pd.DataFrame(dict(date=[f'202{year}-01-03'] * 3, symbol=['C', 'A', 'B'],
                                   MOM20=[1., 2., 3.], label=[0., 1., -1.],
                                   economic_label=[.01, .02, -.01], sample_weight=[1.] * 3))
            for role, year in [('train', 0), ('valid', 1), ('test', 2)]}


def test_bundle_preserves_inference_without_future_target_and_rejects_tamper(tmp_path):
    source = frames()
    source['test'].loc[0, ['label', 'economic_label']] = np.nan
    manifest = write_bundle(tmp_path / 'fold', source, ['MOM20'], identity={'protocol': 'frozen'})
    actual, loaded = read_bundle(tmp_path / 'fold')
    assert actual['bundle_id'] == manifest['bundle_id']
    assert loaded['test'].symbol.tolist() == ['A', 'B', 'C']
    assert np.isnan(loaded['test'].economic_label.iloc[-1])
    path = tmp_path / 'fold' / 'train.csv'
    path.write_text(path.read_text().replace('A', 'X'))
    with pytest.raises(ValueError, match='identity mismatch'):
        read_bundle(tmp_path / 'fold')


def test_overlap_and_infinite_inputs_rejected(tmp_path):
    source = frames()
    source['valid']['date'] = '2020-01-03'
    with pytest.raises(ValueError, match='overlap'):
        write_bundle(tmp_path / 'overlap', source, ['MOM20'], identity={})
    source = frames()
    source['train'].loc[0, 'MOM20'] = np.inf
    with pytest.raises(ValueError, match='Finite'):
        write_bundle(tmp_path / 'infinite', source, ['MOM20'], identity={})


def test_constant_scores_keep_coverage_and_undefined_ic_and_row_invariant_order():
    frame = pd.DataFrame(dict(date=['2023-01-03'] * 5, symbol=list('EDCBA'),
                              score=[1., 1., 1., 1., np.nan], economic_label=[1., 2., 3., 4., 5.],
                              label=[1., 2., 3., 4., 5.]))
    metrics = daily_prediction_metrics(frame, minimum_cross_section=3).iloc[0]
    assert metrics.coverage == .8
    assert metrics.tie_fraction == 1
    assert metrics.ic_unavailable_reason == 'CONSTANT_SCORE'
    assert metrics.rank_ic is None
    expected = ordered_scores(frame, tie_seed=2001).symbol.tolist()
    assert ordered_scores(frame.sample(frac=1, random_state=9), tie_seed=2001).symbol.tolist() == expected
    other = frame.copy()
    other['score'] = [4., 3., 2., 1., 0.]
    paired = compare_predictions(frame, other)
    assert paired['missing_left'] == 1
    assert paired['finite_pairs'] == 4
    assert paired['rank_disagreements'] == 4


def test_receipt_cannot_backdate_model_availability():
    keys = pd.DataFrame({'date': ['2023-01-03'], 'symbol': ['A']})
    args = dict(model_id='ridge', artifact_id='a', bundle_id='b', feature_id='f',
                training_cutoff='2022-06-28', training_completed_at='2026-12-04T10:00:00Z',
                prediction_at='2023-01-03', role='test')
    with pytest.raises(ValueError, match='Availability'):
        prediction_receipt(keys, [1.], prediction_available_at='2026-12-04T09:00:00Z', **args)
    result = prediction_receipt(keys, [np.nan], prediction_available_at='2026-12-04T10:01:00Z', **args)
    assert result.status.iloc[0] == 'MISSING'
    assert result.qualification.iloc[0] == 'HISTORICAL_REUSE_PSEUDO_OOS'
