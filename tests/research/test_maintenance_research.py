import json
from pathlib import Path

import pytest

from factorlab.experiments.maintenance import NotReady, Work
from factorlab.experiments.maintenance_research import ResearchHandler


def test_runner_receipt_recovery_requires_successful_batch(tmp_path, monkeypatch):
    handler = ResearchHandler(lambda context: None)
    work = Work(inputs={}, parameters={}, payload=dict(manifest=dict(commit='a'*40,
        tasks=[dict(id='train', outputs=['artifact.json'])])))
    attempt = tmp_path/'attempt-000001'
    (attempt/'train').mkdir(parents=True)
    (attempt/'train'/'artifact.json').write_text('{"value":42}')
    (attempt/'state.json').write_text(json.dumps(dict(state='SUCCEEDED', commit='a'*40)))
    receipt = handler.recover(work, tmp_path, 'operation')
    assert receipt['artifacts']['train/artifact.json']['path'] == str((attempt/'train'/'artifact.json').resolve())
    assert len(receipt['artifacts']['train/artifact.json']['sha256']) == 64
    (attempt/'state.json').write_text(json.dumps(dict(state='RUNNING', commit='a'*40)))
    monkeypatch.setattr('factorlab.experiments.maintenance_research._live_worker', lambda directory: True)
    with pytest.raises(NotReady, match='still running'):
        handler.recover(work, tmp_path, 'operation')


def test_changed_frozen_inputs_rejected_before_dispatch(tmp_path):
    root = tmp_path/'input'
    root.mkdir()
    (root/'data.json').write_text('{}')
    work = Work(inputs={'data.json': '0'*64}, parameters={}, payload=dict(input_root=str(root), manifest={}))
    handler = ResearchHandler(lambda context: work)
    with pytest.raises(ValueError, match='input changed'):
        handler.execute(work, tmp_path, 'operation')
