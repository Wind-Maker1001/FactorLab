import json
from pathlib import Path

import pytest

from factorlab.experiments.maintenance import NotReady, Work
from factorlab.experiments.maintenance_research import ResearchHandler


def test_runner_receipt_recovery_requires_successful_batch(tmp_path, monkeypatch):
    handler = ResearchHandler(lambda context: None)
    from factorlab.experiments.maintenance import identity
    from factorlab.experiments.research_records import start_task, finish_task
    from factorlab.experiments.research_recovery import installed_identity, task_identity
    manifest = dict(schema_version=1, commit='a'*40, budget_cu=0, timeout_seconds=300,
        tasks=[dict(id='train', entry='bootstrap', parameters={}, inputs={}, device='cpu',
                    memory_budget_mb=512, gpu_memory_limit_mb=None, timeout_seconds=30,
                    outputs=['artifact.json'])])
    work = Work(inputs={}, parameters={}, payload=dict(manifest=manifest))
    monkeypatch.setattr('factorlab.experiments.research_batch.installed_commit', lambda commit: dict(commit=commit))
    source = tmp_path/'submission'/('maintenance-'+identity(manifest)+'.json')
    source.parent.mkdir()
    source.write_text(json.dumps(manifest))
    attempt = tmp_path/'attempt-000001'
    (attempt/'train').mkdir(parents=True)
    task = manifest['tasks'][0]
    bound = task_identity(task, manifest, source, installed_identity(dict(commit=manifest['commit'])), {})
    record = start_task(task, manifest, source, attempt, {}, recovery_identity=bound)
    (attempt/'train'/'artifact.json').write_text('{"value":42}')
    finish_task(record, attempt/'train', dict(id='train', state='SUCCEEDED'))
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
