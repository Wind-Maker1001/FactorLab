"""Checkpoint recovery binds historical evidence to the original merge parents."""
import json
import sys
import subprocess
from types import SimpleNamespace

import pytest

from tools.ci import replay_pr_impact as replay


IDS = dict(merge='merge-sha', base='base-sha', head='head-sha')


def evidence(path):
    summary = dict(current_shards_per_python=3)
    document = dict(baseline_revision='baseline', python=sys.version,
                    test_model=replay.TEST_MODEL, job_model=replay.JOB_MODEL,
                    results=[dict(**IDS, before=summary, after=summary)])
    path.write_text(json.dumps(document), encoding='utf-8')
    return document


def test_resume_skips_completed_case_and_reuses_historical_versions(tmp_path, monkeypatch):
    historical, checkpoint = tmp_path / 'historical.json', tmp_path / 'checkpoint.json'
    evidence(historical)
    checkpoint.write_text(json.dumps(dict(baseline_revision='baseline', python=sys.version,
        results=[dict(**IDS, after=dict(selected_test_files=238))])), encoding='utf-8')
    monkeypatch.setattr(replay, 'identity', lambda *_: IDS)
    monkeypatch.setattr(replay, 'git', lambda *_: b'analyzer-sha')
    monkeypatch.setattr(replay, 'run_case', lambda *_: pytest.fail('completed case rerun'))
    result = replay.replay(tmp_path, 'baseline', ['merge-sha'], 3, checkpoint, historical)
    assert result['results'][0]['after']['selected_test_files'] == 238
    assert result['results'][0]['evidence_origin']['python_matches_current']


def test_each_completed_case_is_saved_before_next_case_fails(tmp_path, monkeypatch):
    historical, checkpoint = tmp_path / 'historical.json', tmp_path / 'checkpoint.json'
    document = evidence(historical)
    second = dict(document['results'][0], merge='second-sha')
    document['results'].append(second)
    historical.write_text(json.dumps(document), encoding='utf-8')
    monkeypatch.setattr(replay, 'identity', lambda _, merge: dict(IDS, merge=merge))
    monkeypatch.setattr(replay, 'git', lambda *_: b'analyzer-sha')

    def run(_, record, *__):
        if record['merge'] == 'second-sha':
            raise RuntimeError('interrupted')
        return dict(record, after=dict(selected_test_files=238))

    monkeypatch.setattr(replay, 'run_case', run)
    with pytest.raises(RuntimeError, match='interrupted'):
        replay.replay(tmp_path, 'baseline', ['merge-sha', 'second-sha'], 3, checkpoint, historical)
    saved = json.loads(checkpoint.read_text(encoding='utf-8'))
    assert [record['merge'] for record in saved['results']] == ['merge-sha']


def test_v2_replay_reuses_round_one_not_previous_current_result(tmp_path, monkeypatch):
    historical = tmp_path / 'historical.json'
    document = evidence(historical)
    document['results'][0]['round_one'] = dict(current_shards_per_python=3, selected_test_files=626)
    document['results'][0]['after']['selected_test_files'] = 238
    historical.write_text(json.dumps(document), encoding='utf-8')
    monkeypatch.setattr(replay, 'identity', lambda *_: IDS)
    monkeypatch.setattr(replay, 'git', lambda *_: b'analyzer-sha')
    monkeypatch.setattr(replay, 'run_case', lambda _, record, *__: dict(record, after={}))
    result = replay.replay(tmp_path, 'baseline', ['merge-sha'], 3,
                           tmp_path / 'checkpoint.json', historical)
    assert result['results'][0]['round_one']['selected_test_files'] == 626


def test_git_timing_includes_direct_batches_and_check_output(tmp_path):
    original_run = subprocess.run
    analyzer = SimpleNamespace(AnalysisCache=dict, subprocess=subprocess,
                               graph=lambda *_: {})

    def select(*_):
        subprocess.run(['git', '--version'], stdout=subprocess.PIPE, check=True)
        subprocess.check_output(['git', '--version'])
        analyzer.graph({'source.py': 'pass'})
        return {'selected': True}

    analyzer.select = select
    plan, _, _, stages = replay.measure(analyzer, tmp_path, 'base', 'head', 'case')
    assert plan == {'selected': True}
    assert stages['cold_git_calls'] == 2
    assert len(stages['graph_seconds']) == 2
    assert subprocess.run is original_run


def test_mismatched_parent_cannot_reuse_historical_measurement(tmp_path, monkeypatch):
    historical = tmp_path / 'historical.json'
    evidence(historical)
    monkeypatch.setattr(replay, 'identity', lambda *_: dict(IDS, head='different-head'))
    monkeypatch.setattr(replay, 'git', lambda *_: b'analyzer-sha')
    with pytest.raises(ValueError, match='merge-parent identity mismatch'):
        replay.replay(tmp_path, 'baseline', ['merge-sha'], 3,
                      tmp_path / 'checkpoint.json', historical)
