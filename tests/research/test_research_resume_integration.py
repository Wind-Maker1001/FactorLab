"""Batch retries reuse issued successful results without rewriting evidence."""
import json
from pathlib import Path

from factorlab.experiments import research_batch as batch
from tests.research.test_research_batch import local_batch, manifest


def test_resume_only_executes_failed_task_and_preserves_all_receipts(local_batch, monkeypatch):
    source, output = local_batch
    calls = []
    fail = [True]
    def run(command, **kwargs):
        if 'bundle' in command:
            batch.bundle_results(output, json.loads((output/'state.json').read_text()))
            return 0
        spec = json.loads(Path(command[-1]).read_text())
        task = spec['task']
        calls.append(task['id'])
        if task['id'] == 'second' and fail[0]:
            return 7
        for name in task['outputs']:
            (Path(spec['output'])/name).write_bytes(b'{}' if name.endswith('.json') else b'complete numerical result')
        return 0
    monkeypatch.setattr(batch, 'run_process', run)
    assert batch.run_batch(source, output)['state'] == 'PARTIAL'
    original = {str(path.relative_to(output)): path.read_bytes()
                for path in (output/'tracker').rglob('*.json')}
    fail[0] = False
    report = batch.run_batch(source, output, resume=True)
    assert report['state'] == 'SUCCEEDED'
    assert calls == ['first', 'second', 'third', 'second']
    assert report['outcomes'][1]['attempt_id'] == 'second-attempt-2'
    for name, value in original.items():
        assert (output/name).read_bytes() == value
    assert (output/'bundles/attempt-000001/samples.npz').is_file()
    calls.clear()
    assert batch.run_batch(source, output, resume=True)['state'] == 'SUCCEEDED'
    assert calls == []
