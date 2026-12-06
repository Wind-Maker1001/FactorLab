"""Acceptance preparation preserves original training and explicit label clocks."""
import importlib.util
import json
from pathlib import Path

import pandas as pd
import pytest


SCRIPT = Path(__file__).resolve().parents[2] / 'tools/validation/p21_05_prospective_research.py'
spec = importlib.util.spec_from_file_location('prospective_acceptance', SCRIPT)
acceptance = importlib.util.module_from_spec(spec)
spec.loader.exec_module(acceptance)


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding='utf-8')


@pytest.fixture
def original(tmp_path):
    source = tmp_path / 'original'
    periods = [dict(period=period, due_at=period + 'T17:00:00Z',
        knowledge_cutoff=period + 'T16:00:00Z') for period in ('2017-04-05', '2017-04-06')]
    dump(source / 'configuration.json', dict(periods=periods, start='2017-04-05T00:00:00Z'))
    inputs = source / 'inputs'
    inputs.mkdir()
    pd.DataFrame([dict(date=pd.Timestamp(row['period']), symbol='A', RAW_RET5=.1,
        exit_date=pd.Timestamp('2017-04-14')) for row in periods]).to_parquet(inputs / 'data.parquet')
    for cycle, row in enumerate(periods):
        model_spec = dict(model_id='ridge')
        dump(inputs / f'ridge-train-{cycle}.json', dict(model_spec=model_spec, decision_cutoff='2016-02-16'))
        dump(inputs / f'ridge-infer-{cycle}.json', dict(provenance=dict(qualification='old'),
            input_sha256=dict(data='old'), target_keys=[[row['period'], 'A']]))
        dump(inputs / f'ridge-snapshot-{cycle}.json', dict(train=dict(inputs={}),
            infer=dict(inputs=dict(data='data.parquet', definition=f'ridge-infer-{cycle}.json'))))
        job = source / 'jobs' / str(cycle)
        dump(job / f'submission/ridge-train-{cycle}.json', {})
        dump(job / 'attempt-000001/train/training.json', dict(model_spec=model_spec,
            checkpoint_sha256=f'original-{cycle}'))
        (job / 'attempt-000001/train/checkpoint.npz').write_bytes(b'original checkpoint')
    return source


def test_prepare_reuses_training_and_hides_engineering_labels(original, tmp_path):
    protocol = tmp_path / 'protocol.json'
    dump(protocol, dict(model_valid_until='2027-01-01T00:00:00Z',
                        prediction_valid_until='2026-12-20T00:00:00Z'))
    output = tmp_path / 'acceptance'
    acceptance.prepare(original, output, protocol, 'commit')
    config = acceptance.read(output / 'configuration.json')
    evidence = acceptance.read(output / 'source-evidence.json')
    assert evidence['mode'] == 'HISTORICAL_REUSE'
    assert evidence['natural_cycle_status'] == 'pending'
    assert evidence['label_availability_clock'] == 'ENGINEERING_SIMULATION_NOT_PROSPECTIVE'
    for cycle, period in enumerate(('2017-04-05', '2017-04-06')):
        snapshot = acceptance.read(config['models']['ridge']['snapshots'][period])
        bindings = snapshot['train']['inputs']
        assert set(bindings) == {'definition', 'checkpoint', 'training'}
        assert (output / 'inputs' / bindings['checkpoint']).read_bytes() == b'original checkpoint'
        labels = pd.read_parquet(config['observation']['ridge']['labels'][period])
        assert (labels.available_at > pd.Timestamp(evidence['immature_tick_at'])).all()
        assert (labels.available_at < pd.Timestamp(evidence['mature_tick_at'])).all()
        inference = acceptance.read(output / f'inputs/ridge-infer-{cycle}.json')
        assert inference['provenance']['qualification'] == acceptance.REUSE


def test_prepare_rejects_ambiguous_original_training(original, tmp_path):
    protocol = tmp_path / 'protocol.json'
    dump(protocol, {})
    dump(original / 'jobs/duplicate/submission/ridge-train-0.json', {})
    with pytest.raises(ValueError, match='unique'):
        acceptance.prepare(original, tmp_path / 'acceptance', protocol, 'commit')
