"""Pinned existing model receipts at the generic prediction reference seam."""
from dataclasses import asdict, replace
import json
from pathlib import Path

import pandas as pd
import pytest

from factorlab.models.receipts import PredictionProvenance, PredictionReceipt, REUSE
from factorlab.models.rolling import RollingDefinition
from factorlab.research.strategy_package_models import (
    MODEL_FIELDS, ReceiptInput, assemble_model_references, freeze_and_register,
)


def receipt(*, qualification='CAUSAL', **changes):
    p = PredictionProvenance(model_id='ridge', implementation_id='ridge-v1',
        artifact_id='frozen-artifact', training_data_id='training', feature_id='features',
        prediction_data_id='prediction', training_cutoff='2026-11-13',
        training_completed_at='2026-11-14T00:00:00Z',
        artifact_available_at='2026-11-14T00:00:00Z', max_label_exit='2026-11-13',
        role='inference', score_semantics='ranking', qualification=qualification,
        experiment_id='experiment', window_id='window')
    p = replace(p, **changes)
    actual = ('2026-12-01T00:00:00Z' if qualification == REUSE
              else changes.get('artifact_available_at', '2026-11-16T20:00:00Z'))
    rows = pd.DataFrame([dict(date='2026-11-16', symbol='REGIME', score=0., status='AVAILABLE',
        generated_at=actual, available_at=actual,
        replay_available_at='2026-11-16T20:00:00Z' if qualification == REUSE else None)])
    return PredictionReceipt(p, rows)


def pin(tmp_path, r):
    path = tmp_path / (r.receipt_id + '.json')
    r.save(path)
    return ReceiptInput(str(path), r.receipt_id,
                        {key: asdict(r.provenance)[key] for key in MODEL_FIELDS})


def assemble(tmp_path, r=None, *, definition=None, descriptor=None):
    return assemble_model_references((descriptor or pin(tmp_path, r or receipt()),),
        definition=definition or RollingDefinition(),
        decisions=pd.DataFrame([dict(date='2026-11-16', decision_at='2026-11-16T21:00:00Z')]),
        expected_universe=pd.DataFrame([dict(date='2026-11-16', symbol=s) for s in ('REGIME', 'GAP')]),
        effective_at={'2026-11-16': '2026-11-16T00:00:00Z'})


def test_pinned_lineage_and_only_admitted_rows(tmp_path):
    r = receipt()
    result = assemble(tmp_path, r)
    row = result.references['REGIME']['prediction'][0]
    assert row['source'] == r.receipt_id
    assert row['payload']['known_at'] == row['observed_at']
    assert row['payload']['provenance']['training_data_id'] == 'training'
    assert row['payload']['provenance']['artifact_id'] == 'frozen-artifact'
    assert row['payload']['provenance']['receipt_id'] != 'frozen-artifact'
    assert result.references['GAP']['prediction'] == []
    assert result.rolling.coverage.gap_reason.tolist() == ['missing_selected_security', None]
    json.dumps(result.references, allow_nan=False)


@pytest.mark.parametrize('changes,reason', [
    ({'training_cutoff': '2026-11-17'}, 'training_cutoff_not_before_target'),
    ({'selection_used': True, 'selection_label_exit': '2026-11-17'}, 'selection_labels_not_mature'),
    ({'artifact_available_at': '2026-11-17T00:00:00Z'}, 'artifact_available_at_after_decision'),
])
def test_future_training_selection_and_publication(tmp_path, changes, reason):
    r = receipt(**changes)
    if 'artifact_available_at' in changes:
        frame = r.predictions
        frame['generated_at'] = changes['artifact_available_at']
        frame['available_at'] = changes['artifact_available_at']
        r = PredictionReceipt(r.provenance, frame)
    result = assemble(tmp_path, r)
    assert not result.references['REGIME']['prediction']
    assert reason in result.rolling.candidates.iloc[0].exclusion_reasons


def test_receipt_and_frozen_model_identity_mismatch(tmp_path):
    descriptor = pin(tmp_path, receipt())
    with pytest.raises(ValueError, match='receipt identity mismatch'):
        assemble(tmp_path, descriptor=replace(descriptor, receipt_id='wrong'))
    with pytest.raises(ValueError, match='Frozen model identity'):
        assemble(tmp_path, descriptor=replace(descriptor,
            model_identity=descriptor.model_identity | {'feature_id': 'changed'}))


def test_historical_reuse_never_replaces_actual_clocks(tmp_path):
    r = receipt(qualification=REUSE)
    descriptor = pin(tmp_path, r)
    assert not assemble(tmp_path, descriptor=descriptor).references['REGIME']['prediction']
    result = assemble(tmp_path, descriptor=descriptor,
                      definition=RollingDefinition(mode='historical_replay'))
    row = result.references['REGIME']['prediction'][0]
    assert row['observed_at'].startswith('2026-11-16')
    assert row['payload']['available_at'].startswith('2026-12-01')
    assert row['payload']['provenance']['qualification'] == REUSE
    assert row['payload']['provenance']['clock_mode'] == 'historical_replay'


def test_synthetic_qualification_is_not_relabelled(tmp_path):
    row = assemble(tmp_path, receipt(qualification='SYNTHETIC')).references['REGIME']['prediction'][0]
    assert row['payload']['provenance']['qualification'] == 'SYNTHETIC'


def test_bundle_binding_uses_existing_verified_loader(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from factorlab.forward import model_bundle
    calls = []
    monkeypatch.setattr(model_bundle, 'load_model_bundle', lambda path: (
        calls.append(path) or SimpleNamespace(metadata={'content_sha256': 'frozen-artifact'})))
    descriptor = replace(pin(tmp_path, receipt()), bundle_path=str(tmp_path), bundle_id='frozen-artifact')
    assert assemble(tmp_path, descriptor=descriptor).references['REGIME']['prediction']
    assert calls == [tmp_path]
    with pytest.raises(ValueError, match='bundle identity'):
        assemble(tmp_path, descriptor=replace(descriptor, bundle_id='different'))


def test_freeze_registers_existing_waiting_state_and_freezes_all_identities(tmp_path):
    from tests.research.test_prospective_contract import contract
    from factorlab.experiments.maintenance import MaintenanceStore
    from factorlab.forward.prospective import load_contract, qualify_evidence
    frozen = contract()
    frozen['strategy_id'] = 'a' * 64
    path = tmp_path / 'frozen.json'
    configuration = dict(id='generic-observation', version='1',
        start='2026-12-06T00:00:00Z', publication_root=str(tmp_path / 'published'),
        periods=[dict(period='cycle', due_at='2026-12-06T00:00:00Z',
                      knowledge_cutoff='2026-12-06T00:00:00Z')],
        node_resources=dict(cpu=1, memory_mb=32), retry=dict(attempts=1, backoff_seconds=1),
        observed_predictions=dict(ridge={}),
        observation=dict(ridge=dict(protocol_path=str(path))))
    replay = dict(package_id=frozen['strategy_id'], account={'initial_cash': 10000},
                  evaluation={'benchmark': 'benchmark'}, data={'data_version': 'v1'})
    store = MaintenanceStore(tmp_path / 'maintenance.sqlite')
    kwargs = dict(contract_path=path, observation_contract=frozen, replay_definition=replay,
        maintenance_configuration=configuration, store=store, root=tmp_path / 'jobs',
        now='2026-12-06T01:00:00Z')
    result = freeze_and_register(**kwargs)
    state = store.snapshot()
    assert len(state['occurrences']) == 1
    assert len(state['nodes']) == 2
    assert all(node['state'] == 'WAITING' for node in state['nodes'])
    assert state['jobs'] == []
    assert result['coordinator'].registry.handlers['prospective_mature', '1']
    saved = load_contract(path)
    assert saved['strategy_package_research']['replay_definition'] == replay
    assert not qualify_evidence(saved, {'kind': 'FROZEN_HISTORICAL_REPLAY'})['independent']
    freeze_and_register(**kwargs)
    assert len(store.snapshot()['occurrences']) == 1
    with pytest.raises(ValueError, match='cannot be overwritten'):
        freeze_and_register(**(kwargs | {'replay_definition': replay | {'account': {'initial_cash': 99}}}))


def test_actual_receipt_through_generic_run_replay(tmp_path):
    from tests.research.test_strategy_package_replay import fixture
    from factorlab.research.strategy_package_replay import run_replay
    from factorlab.strategies.package import build_package, install_package, read_package
    release, definition, inputs = fixture(tmp_path)
    source = tmp_path / 'source'
    code_path = source / 'strategy.py'
    code_path.write_text(code_path.read_text().replace("'feature'", "'prediction'")
                         .replace("'features'", "'receipts'").replace("'value'", "'score'"))
    manifest, _ = read_package(release)
    manifest['requirements']['data']['references']['REGIME'] = {
        'prediction': dict(source='receipts', history_limit=1)}
    archive = tmp_path / 'prediction-strategy.zip'
    manifest = build_package(source, manifest, archive)
    release, _ = install_package(archive, tmp_path / 'prediction-releases')
    definition['package_id'] = manifest['package_id']
    r = receipt()
    rows = pd.concat([r.predictions.assign(date=str(day.date()),
        generated_at=day.strftime('%Y-%m-%dT20:00:00Z'),
        available_at=day.strftime('%Y-%m-%dT20:00:00Z'))
        for day in pd.bdate_range('2026-11-16', '2026-11-20')], ignore_index=True)
    r = PredictionReceipt(r.provenance, rows)
    descriptor = pin(tmp_path, r)
    inputs.pop('reference_observations')
    inputs['prediction_receipt_ridge'] = Path(descriptor.path)
    inputs['prediction_definition'] = tmp_path / 'prediction_definition.json'
    inputs['prediction_definition'].write_text(json.dumps(dict(rolling=asdict(RollingDefinition()),
        receipts=[dict(input='prediction_receipt_ridge', receipt_id=r.receipt_id,
                       model_identity=descriptor.model_identity)])))
    out = tmp_path / 'out'
    assert run_replay(release, definition, inputs, out)['trades'] == 2
    events = json.loads((out / 'events.json').read_text())
    payload = events[0]['references']['REGIME']['observations']['prediction']['payload']
    assert payload['provenance']['artifact_id'] == 'frozen-artifact'
    assert payload['provenance']['receipt_id'] == r.receipt_id


def test_pre_session_causal_publication_and_data_version_store_binding(tmp_path):
    from factorlab.research.data_versions import DataVersionStore
    # Build a minimal real DataVersionStore snapshot so training_data_id is hash-verified.
    normalized = tmp_path / 'normalized'
    symbol_dir = normalized / 'BTCUSDT'
    symbol_dir.mkdir(parents=True)
    idx = pd.date_range('2026-11-10', periods=4, freq='h', tz='UTC')
    pd.DataFrame(dict(open_time=idx, open=1., high=1., low=1., close=1.,
                      volume=1., quote_volume=1., taker_buy_volume=1.,
                      taker_buy_quote_volume=1.)).to_parquet(symbol_dir / 'bars_1h.parquet', index=False)
    pd.DataFrame(dict(funding_time=idx[:1], funding_rate=[0.], mark_price=[1.])).to_parquet(
        symbol_dir / 'funding.parquet', index=False)
    (normalized / 'qualification_manifest.json').write_text(json.dumps(dict(symbols={'BTCUSDT': dict(errors=[])})))
    store_root = tmp_path / 'versions_store'
    version_id = DataVersionStore(store_root).update(normalized)['version_id']

    # Publish prediction the evening BEFORE target civil date (2026-11-15T22:00:00Z for 2026-11-16).
    r = receipt(training_data_id=version_id, artifact_available_at='2026-11-15T21:00:00Z')
    rows = r.predictions.assign(generated_at='2026-11-15T22:00:00Z', available_at='2026-11-15T22:00:00Z')
    r = PredictionReceipt(r.provenance, rows)
    descriptor = replace(pin(tmp_path, r), data_store_path=str(store_root))
    result = assemble_model_references((descriptor,),
        definition=RollingDefinition(),
        decisions=pd.DataFrame([dict(date='2026-11-16', decision_at='2026-11-16T21:00:00Z')]),
        expected_universe=pd.DataFrame([dict(date='2026-11-16', symbol='REGIME')]),
        effective_at=None)
    obs = result.references['REGIME']['prediction'][0]
    assert obs['observed_at'].startswith('2026-11-15T22:00:00')
    assert obs['effective_at'] <= obs['observed_at']
    assert obs['payload']['date'] == '2026-11-16'
    assert obs['payload']['provenance']['training_data_id'] == version_id

    bad_r = receipt(training_data_id='nonexistent_version')
    bad_desc = replace(pin(tmp_path, bad_r), data_store_path=str(store_root))
    with pytest.raises((FileNotFoundError, ValueError)):
        bad_desc.load()


def _prediction_replay_setup(tmp_path, *, history_limit=1, include_pre_session=False):
    from tests.research.test_strategy_package_replay import fixture
    from factorlab.strategies.package import build_package, install_package, read_package

    release, definition, inputs = fixture(tmp_path)
    source = tmp_path / 'source'
    code_path = source / 'strategy.py'
    # Allow arbitrary numeric prediction scores (not just == 0) so we can verify exact score per date.
    code_path.write_text(
        code_path.read_text(encoding='utf-8')
        .replace("'feature'", "'prediction'")
        .replace("'features'", "'receipts'")
        .replace("assert event['references']['REGIME']['observations']['prediction']['payload']['value'] == 0",
                 "assert isinstance(event['references']['REGIME']['observations']['prediction']['payload']['score'], (int, float))")
        .replace("'history_limit': 1", f"'history_limit': {history_limit}"),
        encoding='utf-8',
    )
    manifest, _ = read_package(release)
    manifest['requirements']['data']['references']['REGIME'] = {
        'prediction': dict(source='receipts', history_limit=history_limit)}
    manifest.pop('package_id', None)
    archive = tmp_path / 'prediction-strategy.zip'
    manifest = build_package(source, manifest, archive)
    release, _ = install_package(archive, tmp_path / 'prediction-releases')
    definition['package_id'] = manifest['package_id']
    inputs.pop('reference_observations')
    if include_pre_session:
        cal = json.loads(inputs['calendar'].read_text(encoding='utf-8'))
        cal['sessions'].insert(0, dict(
            date='2026-11-13', open='2026-11-13T14:00:00Z', close='2026-11-13T21:00:00Z'))
        inputs['calendar'].write_text(json.dumps(cal), encoding='utf-8')
    return release, definition, inputs


def _bind_receipts(tmp_path, inputs, receipt_map, *, rolling=None):
    bindings = []
    for name, r in receipt_map.items():
        descriptor = pin(tmp_path, r)
        inputs[name] = Path(descriptor.path)
        bindings.append(dict(input=name, receipt_id=r.receipt_id, model_identity=descriptor.model_identity))
    inputs['prediction_definition'] = tmp_path / 'prediction_definition.json'
    inputs['prediction_definition'].write_text(json.dumps(dict(
        rolling=asdict(rolling or RollingDefinition()), receipts=bindings)), encoding='utf-8')


def test_shared_publication_multi_target_binds_exact_session(tmp_path):
    from factorlab.research.strategy_package_replay import run_replay

    release, definition, inputs = _prediction_replay_setup(tmp_path)
    days = [str(d.date()) for d in pd.bdate_range('2026-11-16', '2026-11-20')]
    base = receipt(training_cutoff='2026-11-13', max_label_exit='2026-11-13',
                   training_completed_at='2026-11-14T00:00:00Z',
                   artifact_available_at='2026-11-14T00:00:00Z')
    # Single early publication timestamp shared across all 5 future target sessions.
    rows = pd.DataFrame([dict(
        date=day, symbol='REGIME', score=float(idx), status='AVAILABLE',
        generated_at='2026-11-15T22:00:00Z', available_at='2026-11-15T22:00:00Z')
        for idx, day in enumerate(days)])
    r = PredictionReceipt(base.provenance, rows)
    _bind_receipts(tmp_path, inputs, {'prediction_receipt_batch': r})
    out = tmp_path / 'out'
    run_replay(release, definition, inputs, out)
    events = json.loads((out / 'events.json').read_text(encoding='utf-8'))
    assert len(events) == len(days)
    for idx, (event, expected_day) in enumerate(zip(events, days)):
        payload = event['references']['REGIME']['observations']['prediction']['payload']
        assert payload['date'] == expected_day
        assert payload['score'] == float(idx)
        assert event['event_id'].startswith('close:' + expected_day)


def test_missing_current_target_never_falls_back_to_prior_session(tmp_path):
    from factorlab.research.strategy_package_replay import run_replay
    from factorlab.strategies.events import ReferenceUnavailable

    release, definition, inputs = _prediction_replay_setup(tmp_path)
    # Omit 2026-11-18 completely so 2026-11-17 must NOT silently backfill 2026-11-18.
    present_days = ['2026-11-16', '2026-11-17', '2026-11-19', '2026-11-20']
    base = receipt()
    rows = pd.DataFrame([dict(
        date=day, symbol='REGIME', score=1.0, status='AVAILABLE',
        generated_at=day + 'T20:00:00Z', available_at=day + 'T20:00:00Z')
        for day in present_days])
    r = PredictionReceipt(base.provenance, rows)
    _bind_receipts(tmp_path, inputs, {'prediction_receipt_gap': r})
    out = tmp_path / 'out'
    with pytest.raises(ReferenceUnavailable, match='2026-11-18'):
        run_replay(release, definition, inputs, out)
    coverage = pd.read_parquet(out / 'prediction_coverage.parquet')
    gap_row = coverage.loc[coverage.date == pd.Timestamp('2026-11-18')].iloc[0]
    assert gap_row['status'] == 'MISSING'
    assert gap_row['gap_reason'] == 'no_eligible_model'


def test_late_published_target_prediction_rejected_without_fallback(tmp_path):
    from factorlab.research.strategy_package_replay import run_replay
    from factorlab.strategies.events import ReferenceUnavailable

    release, definition, inputs = _prediction_replay_setup(tmp_path)
    days = [str(d.date()) for d in pd.bdate_range('2026-11-16', '2026-11-20')]
    base = receipt()
    rows = pd.DataFrame([dict(
        date=day, symbol='REGIME', score=1.0, status='AVAILABLE',
        generated_at=day + ('T22:00:00Z' if day == '2026-11-18' else 'T20:00:00Z'),
        available_at=day + ('T22:00:00Z' if day == '2026-11-18' else 'T20:00:00Z'))
        for day in days])
    r = PredictionReceipt(base.provenance, rows)
    _bind_receipts(tmp_path, inputs, {'prediction_receipt_late': r})
    out = tmp_path / 'out'
    with pytest.raises(ReferenceUnavailable, match='2026-11-18'):
        run_replay(release, definition, inputs, out)
    candidates = pd.read_parquet(out / 'prediction_candidates.parquet')
    late_row = candidates.loc[candidates.date == pd.Timestamp('2026-11-18')].iloc[0]
    assert not late_row['eligible']
    assert 'available_at_after_decision' in tuple(late_row['exclusion_reasons'])


def test_qualified_pre_session_prediction_admitted_in_replay(tmp_path):
    from factorlab.research.strategy_package_replay import run_replay

    release, definition, inputs = _prediction_replay_setup(tmp_path)
    days = list(pd.bdate_range('2026-11-16', '2026-11-20'))
    base = receipt()
    rows = pd.DataFrame([dict(
        date=str(day.date()), symbol='REGIME', score=float(idx + 10), status='AVAILABLE',
        generated_at=(day - pd.Timedelta(days=1)).strftime('%Y-%m-%dT22:00:00Z'),
        available_at=(day - pd.Timedelta(days=1)).strftime('%Y-%m-%dT22:00:00Z'))
        for idx, day in enumerate(days)])
    r = PredictionReceipt(base.provenance, rows)
    _bind_receipts(tmp_path, inputs, {'prediction_receipt_presession': r})
    out = tmp_path / 'out'
    assert run_replay(release, definition, inputs, out)['trades'] == 2
    events = json.loads((out / 'events.json').read_text(encoding='utf-8'))
    for idx, (event, day) in enumerate(zip(events, days)):
        obs = event['references']['REGIME']['observations']['prediction']
        assert obs['payload']['date'] == str(day.date())
        assert obs['payload']['score'] == float(idx + 10)
        assert pd.Timestamp(obs['observed_at']) <= pd.Timestamp(event['event_time'])


def test_multiple_receipts_match_rolling_admission_selection(tmp_path):
    from factorlab.research.strategy_package_replay import run_replay

    release, definition, inputs = _prediction_replay_setup(tmp_path)
    days = [str(d.date()) for d in pd.bdate_range('2026-11-16', '2026-11-20')]
    older_base = receipt(artifact_id='older-artifact', window_id='w1',
                         training_cutoff='2026-11-12', max_label_exit='2026-11-12',
                         training_completed_at='2026-11-13T00:00:00Z',
                         artifact_available_at='2026-11-13T00:00:00Z')
    older_rows = pd.DataFrame([dict(
        date=day, symbol='REGIME', score=1.0, status='AVAILABLE',
        generated_at='2026-11-15T20:00:00Z', available_at='2026-11-15T20:00:00Z')
        for day in days])
    older = PredictionReceipt(older_base.provenance, older_rows)

    newer_base = receipt(artifact_id='newer-artifact', window_id='w2',
                         training_cutoff='2026-11-17', max_label_exit='2026-11-17',
                         training_completed_at='2026-11-17T22:00:00Z',
                         artifact_available_at='2026-11-17T23:00:00Z')
    newer_rows = pd.DataFrame([dict(
        date=day, symbol='REGIME', score=9.0, status='AVAILABLE',
        generated_at='2026-11-18T18:00:00Z', available_at='2026-11-18T18:00:00Z')
        for day in days[2:]])
    newer = PredictionReceipt(newer_base.provenance, newer_rows)

    _bind_receipts(tmp_path, inputs, {
        'prediction_receipt_older': older,
        'prediction_receipt_newer': newer,
    })
    out = tmp_path / 'out'
    run_replay(release, definition, inputs, out)
    events = json.loads((out / 'events.json').read_text(encoding='utf-8'))
    selected_ids = [e['references']['REGIME']['observations']['prediction']['payload']['provenance']['receipt_id']
                    for e in events]
    assert selected_ids == [older.receipt_id, older.receipt_id,
                            newer.receipt_id, newer.receipt_id, newer.receipt_id]
    scores = [e['references']['REGIME']['observations']['prediction']['payload']['score'] for e in events]
    assert scores == [1.0, 1.0, 9.0, 9.0, 9.0]


def test_bounded_prediction_history_excludes_future_targets(tmp_path):
    from factorlab.research.strategy_package_replay import run_replay

    release, definition, inputs = _prediction_replay_setup(tmp_path, history_limit=2, include_pre_session=True)
    all_days = ['2026-11-13', '2026-11-16', '2026-11-17', '2026-11-18', '2026-11-19', '2026-11-20']
    base = receipt(training_cutoff='2026-11-11', max_label_exit='2026-11-11',
                   training_completed_at='2026-11-12T00:00:00Z',
                   artifact_available_at='2026-11-12T00:00:00Z')
    # All 6 targets published together in advance on 2026-11-12T22:00:00Z.
    rows = pd.DataFrame([dict(
        date=day, symbol='REGIME', score=float(idx), status='AVAILABLE',
        generated_at='2026-11-12T22:00:00Z', available_at='2026-11-12T22:00:00Z')
        for idx, day in enumerate(all_days)])
    r = PredictionReceipt(base.provenance, rows)
    _bind_receipts(tmp_path, inputs, {'prediction_receipt_hist': r})
    out = tmp_path / 'out'
    run_replay(release, definition, inputs, out)
    events = json.loads((out / 'events.json').read_text(encoding='utf-8'))
    assert len(events) == 5
    for idx, event in enumerate(events):
        history = event['references']['REGIME']['history']['prediction']
        hist_dates = [obs['payload']['date'] for obs in history]
        expected_pair = [all_days[idx], all_days[idx + 1]]
        assert hist_dates == expected_pair
        assert all(d <= all_days[idx + 1] for d in hist_dates)
        assert event['references']['REGIME']['observations']['prediction']['payload']['date'] == all_days[idx + 1]
