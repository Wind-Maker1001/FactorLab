import json
import os
from pathlib import Path

import pandas as pd
import pytest

from factorlab.dataset.identity import file_hash, json_hash
from factorlab.research.model_benchmark.exchange import prediction_receipt, write_bundle
from factorlab.research.model_benchmark.receipt_upgrade import maturity_evidence, upgrade_suite


def test_original_calendar_exit_not_business_day_guess():
    calendar = pd.to_datetime(['2023-06-28', '2023-06-29', '2023-06-30', '2023-07-03', '2023-07-05'])
    frames = {role: pd.DataFrame({'date': [date]}) for role, date in
              [('train', '2023-06-28'), ('valid', '2023-06-30')]}
    evidence = maturity_evidence({'partitions': {'train': {'end': '2023-06-28'}}}, frames, calendar)
    assert evidence['observed_train_label_exit'] == '2023-06-30'
    assert evidence['observed_validation_label_exit'] == '2023-07-05'
    assert evidence['max_label_exit'] is None
    assert evidence['issue'].startswith('LEGACY_SIGNAL_CUTOFF')


@pytest.mark.parametrize('model', ['lightgbm', 'ridge', 'factor_score'])
def test_upgrade_public_contract_preserves_clocks_and_selection(tmp_path, model, monkeypatch):
    import factorlab.models
    contract = Path(os.environ['P20_03_CONTRACT_SOURCE'])
    monkeypatch.setattr(factorlab.models, '__path__',
                        [str(contract / 'src/factorlab/models'), *factorlab.models.__path__])
    from factorlab.models.receipts import PredictionReceipt

    snapshot = tmp_path / 'snapshot'
    (snapshot / 'raw').mkdir(parents=True)
    calendar = pd.bdate_range('2023-01-02', periods=9)
    raw = snapshot / 'raw/A.json'
    raw.write_text(json.dumps({'chart': {'result': [{'timestamp': [
        int(d.tz_localize('America/New_York').timestamp()) for d in calendar]}]}}))
    frames = {role: pd.DataFrame(dict(date=[calendar[i].strftime('%Y-%m-%d')], symbol=['A'],
                                    x=[1.], label=[1.], economic_label=[.1], sample_weight=[1.]))
              for role, i in [('train', 0), ('valid', 3), ('test', 6)]}
    source = dict(fold=2023, raw_artifacts={'A': file_hash(raw)}, feature_id='feature')
    bundle = write_bundle(tmp_path / 'bundles/2023', frames, ['x'], identity=source)
    worker = tmp_path / 'suite/arm/model'
    worker.mkdir(parents=True)
    (worker / 'model.txt').write_text('preserved model')
    checkpoint = dict(path='model.txt', sha256=file_hash(worker / 'model.txt'))
    completed = '2026-12-04T10:00:00+00:00'
    available = '2026-12-04T10:00:01+00:00'
    predictions = {}
    for role, frame in frames.items():
        exchange = prediction_receipt(frame, [2.], model_id='model', artifact_id=checkpoint['sha256'],
            bundle_id=bundle['bundle_id'], feature_id='feature', training_cutoff='2023-01-02',
            training_completed_at=completed, prediction_available_at=available,
            prediction_at=frame.date, role=role)
        path = worker / (role + '.csv')
        exchange.to_csv(path, index=False)
        predictions[role] = dict(path=path.name, sha256=file_hash(path))
    result = dict(identity=dict(source=source, bundle_id=bundle['bundle_id'], model=model,
                                protocol_id='protocol'), model_id='model', implementation='implementation',
                  checkpoint=checkpoint, predictions=predictions, trained_at=completed)
    result['result_id'] = json_hash(result)
    (worker / 'result.json').write_text(json.dumps(result))
    output = tmp_path / 'upgraded'
    summary = upgrade_suite(tmp_path / 'suite', tmp_path / 'bundles', snapshot, output)
    assert len(summary['receipts']) == 3
    for entry in summary['receipts']:
        receipt = PredictionReceipt.load(output / entry['path'], expected_id=entry['receipt_id'])
        assert receipt.provenance.selection_used == (model == 'lightgbm')
        assert receipt.provenance.selection_label_exit == ('2023-01-09' if model == 'lightgbm' else None)
        assert receipt.provenance.max_label_exit is None
        assert receipt.provenance.training_cutoff == '2023-01-02'
        assert receipt.provenance.training_completed_at == completed
        assert receipt.provenance.artifact_available_at is None
        assert receipt.predictions.generated_at.isna().all()
        assert receipt.predictions.available_at.eq(pd.Timestamp(available)).all()
        assert receipt.predictions.replay_available_at.isna().all()
        assert receipt.provenance.role == ('validation' if entry['role'] == 'valid' else entry['role'])
    with pytest.raises(FileExistsError):
        upgrade_suite(tmp_path / 'suite', tmp_path / 'bundles', snapshot, output)
