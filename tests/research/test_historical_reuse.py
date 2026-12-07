from copy import deepcopy
import json

import pandas as pd
import pytest

from factorlab.research.historical_reuse import project_clocks, validate_provenance
from factorlab.cross_market.calendar import SessionCalendar
from factorlab.research.strategy_package_replay import run_replay
from examples.strategy_package_research.prepare import prepare


def test_explicit_clocks_preserved_and_formal_close_required():
    schedule = pd.DataFrame({'date': ['2024-01-02'], 'open': ['2024-01-02T14:30:00Z'],
                             'close': ['2024-01-02T21:00:00Z']}).set_index('date')
    calendar = SessionCalendar(schedule, 'US', 'America/New_York', 'test')
    original = pd.DataFrame({'date': pd.to_datetime(['2024-01-02']),
                             'available_at': ['2026-12-03T00:00:00Z'],
                             'replay_available_at': ['2024-01-02T21:00:00Z']})
    projected = project_clocks(original, 'bars', calendar)
    assert str(projected.actual_available_at.iloc[0]) == '2026-12-03 00:00:00+00:00'
    assert str(projected.available_at.iloc[0]) == '2024-01-02 21:00:00+00:00'
    assert original.available_at.iloc[0] == '2026-12-03T00:00:00Z'
    earlier = original.copy()
    earlier['replay_available_at'] = '2024-01-02T20:59:59Z'
    with pytest.raises(ValueError, match='formal session'):
        project_clocks(earlier, 'bars', calendar)
    with pytest.raises(ValueError, match='actual and replay'):
        project_clocks(original.drop(columns='available_at'), 'bars', calendar)


def test_provenance_cannot_claim_prospective_or_other_source():
    data = dict(source_id='source', data_version='version')
    provenance = dict(schema_version=1, **data, clock_policy='EX_POST_SESSION_RECONSTRUCTION',
                      universe_policy='FIXED_RETROSPECTIVE_SAMPLE', independent_prospective=False,
                      source_receipts={'original': 'a' * 64})
    assert validate_provenance(provenance, data) == provenance
    for change in [{'independent_prospective': True}, {'source_id': 'another'},
                   {'clock_policy': 'POINT_IN_TIME'}]:
        with pytest.raises(ValueError, match='retrospective-only'):
            validate_provenance(dict(provenance, **change), data)


def test_runner_manifest_accepts_explicit_historical_provenance(tmp_path, monkeypatch):
    from factorlab.experiments.research_tasks import load_manifest

    path = prepare(tmp_path / 'inputs', commit='a' * 40)
    monkeypatch.setenv('FACTORLAB_RESEARCH_STRATEGY_ROOT', str(path.parent / 'releases'))
    manifest = json.loads(path.read_text())
    manifest['tasks'][0]['inputs']['historical_provenance'] = 'historical_provenance.json'
    (path.parent / 'historical_provenance.json').write_text('{}')
    path.write_text(json.dumps(manifest))
    loaded = load_manifest(path)
    assert loaded['tasks'][0]['inputs']['historical_provenance'] == 'historical_provenance.json'


def test_historical_clock_projection_financial_parity(tmp_path):
    root = tmp_path / 'inputs'
    prepare(root, commit='a' * 40)
    names = ['bars', 'calendar', 'securities', 'fees', 'actions', 'benchmark', 'reference_observations']
    inputs = {name: root / (name + '.json') for name in names}
    definition = json.loads((root / 'definition.json').read_text())
    release = root / 'releases' / definition['package_id']
    original = run_replay(release, definition, inputs, tmp_path / 'original')
    calendar = json.loads(inputs['calendar'].read_text())
    closes = {row['date']: row['close'] for row in calendar['sessions']}
    for name in ['bars', 'securities']:
        rows = json.loads(inputs[name].read_text())
        for row in rows:
            row['available_at'] = '2026-12-03T00:00:00Z'
            row['replay_available_at'] = closes[row['date']] if name == 'bars' else '2010-01-01T00:00:00Z'
        inputs[name].write_text(json.dumps(rows))
    historical = deepcopy(definition)
    historical['data'] = dict(source_kind='HISTORICAL_REUSE', source_id='synthetic-clock-counterexample', data_version='v1')
    provenance = dict(schema_version=1, source_id=historical['data']['source_id'], data_version='v1',
        clock_policy='EX_POST_SESSION_RECONSTRUCTION', universe_policy='FIXED_RETROSPECTIVE_SAMPLE',
        independent_prospective=False, source_receipts={'synthetic_original': 'a' * 64})
    inputs['historical_provenance'] = root / 'historical_provenance.json'
    inputs['historical_provenance'].write_text(json.dumps(provenance))
    replay = run_replay(release, historical, inputs, tmp_path / 'historical')
    for field in ['final_nav', 'final_cash', 'final_available_cash', 'trades', 'rejections']:
        assert replay[field] == original[field]
    for name in ['nav', 'trades', 'positions', 'rejections']:
        pd.testing.assert_frame_equal(pd.read_parquet(tmp_path / 'original' / (name + '.parquet')),
                                      pd.read_parquet(tmp_path / 'historical' / (name + '.parquet')))
    assert replay['definition']['data']['source_kind'] == 'HISTORICAL_REUSE'
    assert json.loads(inputs['bars'].read_text())[0]['available_at'] == '2026-12-03T00:00:00Z'
    with pytest.raises(ValueError, match='invalid logical'):
        run_replay(release, historical, {key: value for key, value in inputs.items()
                                       if key != 'historical_provenance'}, tmp_path / 'missing')
