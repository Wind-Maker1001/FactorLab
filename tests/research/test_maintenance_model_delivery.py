import json

import pytest

from factorlab.experiments.maintenance import NotReady, identity
from factorlab.experiments.maintenance_model_delivery import (
    PredictionConsumerHandler, PredictionPublishHandler, EnsembleTargetsConsumer,
)


def context(tmp_path):
    payload = {'schema': 'FACTORLAB_PREDICTION_RECEIPT_V1',
               'provenance': {}, 'source_ids': [], 'predictions': []}
    receipt_id = identity(payload)
    path = tmp_path / 'source.json'
    path.write_text(json.dumps(dict(payload, receipt_id=receipt_id)))
    return {'now': '2026-12-05T00:00:00Z',
            'node': {'parameters': {'dependency': 'predict', 'consumer': 'paper'}},
            'dependencies': {'predict': {'receipt_path': str(path), 'receipt_id': receipt_id,
                'model_valid_until': '2027-01-01T00:00:00Z',
                'prediction_valid_until': '2026-12-06T00:00:00Z'}}}


def test_publish_recover_without_source_or_local_receipt(tmp_path):
    ctx = context(tmp_path)
    handler = PredictionPublishHandler(tmp_path / 'published', clock=lambda: '2026-12-05T00:00:00Z')
    work = handler.prepare(ctx)
    result = handler.execute(work, tmp_path / 'job', 'stable-operation')
    (tmp_path / 'source.json').unlink()
    assert handler.recover(work, tmp_path / 'new-job', 'stable-operation') == result
    assert handler.execute(work, tmp_path / 'new-job', 'stable-operation') == result


@pytest.mark.parametrize(('field', 'reason'), [
    ('model_valid_until', 'expired_model'),
    ('prediction_valid_until', 'missing_prediction'),
])
def test_expiration_reasons(tmp_path, field, reason):
    ctx = context(tmp_path)
    ctx['dependencies']['predict'][field] = ctx['now']
    with pytest.raises(NotReady, match=reason):
        PredictionPublishHandler(tmp_path / 'published', clock=lambda: '2026-12-05T00:00:00Z').prepare(ctx)


def test_prepared_work_expires_before_execute_and_recover(tmp_path):
    ctx = context(tmp_path)
    clock = ['2026-12-05T00:00:00Z']
    handler = PredictionPublishHandler(tmp_path / 'published', clock=lambda: clock[0])
    work = handler.prepare(ctx)
    handler.execute(work, tmp_path, 'completed')
    clock[0] = '2026-12-06T00:00:00Z'
    with pytest.raises(NotReady, match='missing_prediction'):
        handler.execute(work, tmp_path, 'not-published')
    with pytest.raises(NotReady, match='missing_prediction'):
        handler.recover(work, tmp_path, 'completed')


def test_publication_without_research_libraries(tmp_path):
    import subprocess
    import sys
    ctx = context(tmp_path)
    script = '''
import importlib.abc, json, sys
class NoResearch(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in {'torch', 'numpy', 'pandas', 'sklearn', 'lightgbm', 'xgboost'}:
            raise ImportError('Research dependency forbidden: ' + fullname)
sys.meta_path.insert(0, NoResearch())
from factorlab.experiments.maintenance_model_delivery import PredictionPublishHandler
handler = PredictionPublishHandler(sys.argv[2], clock=lambda: '2026-12-05T00:00:00Z')
work = handler.prepare(json.loads(sys.argv[1]))
result = handler.execute(work, None, 'lightweight-operation')
assert result['status'] == 'published'
assert handler.recover(work, None, 'lightweight-operation') == result
'''
    subprocess.run([sys.executable, '-I', '-c', script, json.dumps(ctx),
                    str(tmp_path / 'lightweight')], check=True, capture_output=True, text=True)


def test_inactive_consumer(tmp_path):
    with pytest.raises(NotReady, match='inactive_consumer'):
        PredictionConsumerHandler({}).prepare(context(tmp_path))


def test_corrupt_published_receipt_rejected(tmp_path):
    ctx = context(tmp_path)
    handler = PredictionPublishHandler(tmp_path / 'published', clock=lambda: '2026-12-05T00:00:00Z')
    work = handler.prepare(ctx)
    result = handler.execute(work, tmp_path, 'operation')
    from pathlib import Path
    path = Path(result['receipt_path'])
    data = json.loads(path.read_text())
    data['source_ids'] = ['tampered']
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match='identity mismatch'):
        handler.recover(work, tmp_path, 'operation')


@pytest.mark.parametrize('known_maturity', [True, False])
def test_targets_consume_existing_topk_and_recover(tmp_path, known_maturity):
    import pandas as pd
    from factorlab.models.receipts import PredictionProvenance, receipt_from_scores
    ctx = context(tmp_path)
    source = tmp_path / 'real.json'
    provenance = PredictionProvenance(
        model_id='m', implementation_id='i', artifact_id='a', training_data_id='t',
        feature_id='f', prediction_data_id='p', training_cutoff='2026-12-01',
        training_completed_at='2026-12-02T00:00:00Z',
        artifact_available_at='2026-12-02T00:00:00Z',
        max_label_exit='2026-12-01' if known_maturity else None,
        role='inference', score_semantics='ordering', qualification='research',
        experiment_id='e', window_id='w')
    receipt = receipt_from_scores(provenance, pd.DataFrame({
        'date': ['2026-12-05'] * 2, 'symbol': ['A', 'B'], 'score': [1., 2.]}),
        generated_at='2026-12-05T00:00:00Z', available_at='2026-12-05T00:00:00Z')
    receipt.save(source)
    ctx['dependencies']['predict'].update(receipt_path=str(source), receipt_id=receipt.receipt_id)
    consumer = EnsembleTargetsConsumer(tmp_path / 'targets', signal_dates=['2026-12-05'],
        decisions=[{'date': '2026-12-05', 'decision_at': '2026-12-05T01:00:00Z'}],
        rolling_definition={'mode': 'causal_live'},
        expected_universe=[{'date': '2026-12-05', 'symbol': symbol} for symbol in ['A', 'B']],
        top_k=1, rebalance_every=1, clock=lambda: '2026-12-05T02:00:00Z')
    handler = PredictionConsumerHandler({'paper': consumer})
    work = handler.prepare(ctx)
    if not known_maturity:
        with pytest.raises(NotReady, match='no eligible rolling candidate'):
            handler.execute(work, tmp_path / 'job', 'operation')
        return
    result = handler.execute(work, tmp_path / 'job', 'operation')
    assert result['status'] == 'targets_constructed'
    rows = json.loads(__import__('pathlib').Path(result['targets_path']).read_text())['targets']
    assert [row['symbol'] for row in rows] == ['B']
    source.unlink()
    assert handler.recover(work, tmp_path / 'restart', 'operation') == result
