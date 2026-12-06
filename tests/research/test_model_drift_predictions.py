import numpy as np
import pandas as pd
import pytest

from factorlab.models.receipts import PredictionProvenance, PredictionReceipt, REUSE
from factorlab.research.model_drift.predictions import evaluate_predictions, ensemble_diagnostics

ASSETS = ['A', 'B', 'C', 'D']


def receipt(*, semantics='raw_score', clock='2025-01-02T15:00:00Z', reverse=False,
            constant=False, qualification=REUSE, replay=None):
    provenance = PredictionProvenance(model_id='ridge', implementation_id='ridge1', artifact_id='artifact',
        training_data_id='train', feature_id='features', prediction_data_id='test',
        training_cutoff='2024-12-01', training_completed_at=None, artifact_available_at=None,
        max_label_exit='2024-12-01', role='test', score_semantics=semantics,
        qualification=qualification, experiment_id='experiment', window_id='window')
    rows = []
    for date in ('2025-01-02', '2025-01-03'):
        for i, symbol in enumerate(ASSETS):
            rows.append(dict(date=date, symbol=symbol, score=1 if constant else (4-i if reverse else i+1),
                status='AVAILABLE', generated_at=None, available_at=clock, replay_available_at=replay))
    return PredictionReceipt(provenance, pd.DataFrame(rows))


def labels():
    return pd.DataFrame([dict(date=date, symbol=symbol, label=float(i+1),
        label_exit='2025-01-04T15:00:00Z', available_at='2025-01-05T15:00:00Z')
        for date in ('2025-01-02', '2025-01-03') for i, symbol in enumerate(ASSETS)])


def evaluate(model=None, outcomes=None, **kwargs):
    return evaluate_predictions(model or receipt(), labels() if outcomes is None else outcomes,
        as_of=kwargs.pop('as_of', '2025-01-06T00:00:00Z'), expected_assets=ASSETS,
        window_days=2, min_assets=2, groups=2, **kwargs)


def test_maturity_requires_publication_and_exit():
    result = evaluate(as_of='2025-01-04T20:00:00Z')
    assert result['mature_labels'] == 0
    assert result['metrics']['rank_ic']['status'] == 'NOT_COMPUTABLE'
    assert evaluate()['metrics']['rank_ic']['value'] == pytest.approx(1)


def test_future_label_values_cannot_change_current_metrics():
    original = labels()
    changed = original.assign(label=[np.inf, -100, np.nan, 999]*2)
    cutoff = '2025-01-04T20:00:00Z'
    assert evaluate(outcomes=original, as_of=cutoff) == evaluate(outcomes=changed, as_of=cutoff)


def test_score_first_groups_do_not_shrink_to_mature_survivors():
    outcomes = labels()
    outcomes.loc[outcomes.symbol.eq('D'), 'available_at'] = '2025-02-01T00:00:00Z'
    result = evaluate(outcomes=outcomes)
    assert result['daily'][0]['group_2'] is None
    assert result['daily'][0]['top_bottom'] is None
    assert result['daily'][0]['effective_coverage'] == .75


def test_error_metrics_require_explicit_matching_scale():
    assert evaluate()['metrics']['rmse']['status'] == 'NOT_COMPUTABLE'
    result = evaluate(target_semantics='raw_score')
    assert result['metrics']['rmse']['value'] == 0
    assert result['metrics']['direction_accuracy']['value'] == 1
    with pytest.raises(ValueError, match='target-scale'):
        evaluate(receipt(semantics='rank_score'), target_semantics='rank_score')
    with pytest.raises(ValueError):
        evaluate(target_semantics='expected_return')


def test_unknown_actual_clocks_are_not_reconstructed():
    model = receipt(clock=None, replay='2025-01-02T15:00:00Z')
    assert evaluate(model)['available_predictions'] == 0
    assert evaluate(model, clock='REPLAY')['metrics']['rank_ic']['value'] == pytest.approx(1)
    with pytest.raises(ValueError, match='historical reuse'):
        evaluate(receipt(qualification='NATURAL_TIME_FORWARD'), clock='REPLAY')


def test_ensemble_coverage_includes_wholly_unavailable_sessions():
    original = receipt()
    rows = original.predictions
    rows.loc[rows.date.eq(pd.Timestamp('2025-01-03')), 'available_at'] = pd.Timestamp('2025-02-01', tz='UTC')
    delayed = PredictionReceipt(original.provenance, rows)
    result = ensemble_diagnostics({'one': delayed}, as_of='2025-01-06T00:00:00Z', expected_assets=ASSETS)
    assert result['members']['one']['coverage']['value'] == .5
    unavailable = receipt(clock=None)
    result = ensemble_diagnostics({'one': unavailable}, as_of='2025-01-06T00:00:00Z', expected_assets=ASSETS)
    assert result['members']['one']['coverage']['value'] == 0


def test_constant_predictions_explicitly_undefined():
    result = evaluate(receipt(constant=True))
    assert result['metrics']['rank_ic']['value'] is None
    assert result['metrics']['icir']['status'] == 'NOT_COMPUTABLE'


def test_order_invariance_and_rolling_window():
    first = evaluate()
    assert evaluate(outcomes=labels().sample(frac=1, random_state=4)) == first
    assert first['rolling'][0]['rank_ic'] is None
    assert first['rolling'][1]['rank_ic'] == pytest.approx(1)


def test_label_vintage_and_time_contracts():
    with pytest.raises(ValueError, match='Duplicate outcome'):
        evaluate(outcomes=pd.concat([labels(), labels().iloc[:1]]))
    with pytest.raises(ValueError, match='publication precedes'):
        evaluate(outcomes=labels().assign(available_at='2025-01-01T00:00:00Z'))
    with pytest.raises(ValueError, match='timezone-aware'):
        evaluate(as_of='2025-01-06')


def test_multimodel_disagreement_and_fixed_contributions():
    result = ensemble_diagnostics({'up':receipt(), 'down':receipt(reverse=True)},
        as_of='2025-01-06T00:00:00Z', expected_assets=ASSETS, weights={'up':.25, 'down':.75})
    assert result['pairs'][0]['rank_correlation']['value'] == pytest.approx(-1)
    assert result['common_predictions'] == 8
    assert result['rank_disagreement']['value'] > 0
    assert result['members']['up']['mean_rank_contribution']['value'] == pytest.approx(.15625)
    assert result['contribution_semantics'].endswith('NOT_RETURN')


def test_async_members_do_not_enter_common_support_early():
    result = ensemble_diagnostics({'early':receipt(), 'late':receipt(clock='2025-02-01T00:00:00Z')},
        as_of='2025-01-06T00:00:00Z', expected_assets=ASSETS)
    assert result['status'] == 'INSUFFICIENT_DATA'
    assert result['common_predictions'] == 0
    assert result['members']['late']['coverage']['value'] == 0
    assert result['pairs'][0]['rank_correlation']['status'] == 'NOT_COMPUTABLE'


def test_constant_ensemble_and_weights():
    models = {'one':receipt(constant=True), 'two':receipt(constant=True)}
    result = ensemble_diagnostics(models, as_of='2025-01-06T00:00:00Z', expected_assets=ASSETS)
    assert result['rank_disagreement']['value'] == 0
    assert result['pairs'][0]['rank_correlation']['status'] == 'NOT_COMPUTABLE'
    with pytest.raises(ValueError, match='sum to one'):
        ensemble_diagnostics(models, as_of='2025-01-06T00:00:00Z', expected_assets=ASSETS,
                             weights={'one':1, 'two':1})
