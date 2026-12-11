"""Maintenance adapter for the existing isolated Research Runner."""
from factorlab.experiments.workload_registry import workload_scope
from pathlib import Path
import json
import os

from factorlab.experiments.maintenance import NotReady, Retryable, Work, encode, identity


def _live_worker(directory):
    import psutil
    root = str(directory.resolve())
    for process in psutil.process_iter(['pid', 'cmdline']):
        try:
            command = process.info['cmdline'] or []
            if (process.pid != os.getpid() and 'factorlab.experiments.research_batch' in command
                    and any(root in argument for argument in command)):
                return True
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return False


def stage_inputs(source_root, destination, names):
    """Bind immutable Runner inputs without copying panel bytes or using symlinks."""
    from factorlab.experiments.research_tasks import input_path
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    for name in names:
        source = input_path(source_root, name)
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            if not target.samefile(source):
                raise ValueError('Conflicting staged research input: ' + name)
        else:
            os.link(source, target)
    return destination


class ResearchHandler:
    """A factory freezes inputs; execution and Tracker records remain Runner-owned."""
    def __init__(self, prepare, *, dispatch=None):
        self.prepare = prepare
        self.dispatch = dispatch

    @workload_scope()
    def recover(self, work, directory, operation):
        for attempt in sorted(directory.glob('attempt-*'), reverse=True):
            state_path = attempt/'state.json'
            if not state_path.exists():
                continue
            state = json.loads(state_path.read_text(encoding='utf-8'))
            if state['state'] == 'SUCCEEDED':
                manifest = work.payload['manifest']
                if state['commit'] != manifest['commit']:
                    raise ValueError('Research result commit differs from frozen job')
                artifacts = {}
                from factorlab.experiments.lifecycle import artifact_receipt
                from factorlab.experiments.research_tasks import relative_path
                from factorlab.experiments.research_recovery import task_attempt, task_identity, installed_identity
                from factorlab.experiments.research_batch import installed_commit
                installed = installed_identity(installed_commit(manifest['commit']))
                source = directory/'submission'/('maintenance-'+identity(manifest)+'.json')
                identities = {}
                for task in manifest['tasks']:
                    selected = task_attempt(attempt, task, task_identity(
                        task, manifest, source, installed, identities), resume=True)
                    if not selected.reused:
                        raise ValueError('Research result is not content-verified: '+task['id'])
                    for name in task['outputs']:
                        path = selected.directory/relative_path(name)
                        artifacts[task['id']+'/'+name] = artifact_receipt(path)
                return dict(operation=operation, artifacts=artifacts,
                            state_path=str(state_path), commit=state['commit'])
        if _live_worker(directory):
            raise NotReady('Previous research worker is still running')
        return None

    @workload_scope()
    def execute(self, work, directory, operation):
        from factorlab.experiments.research_batch import run_batch
        manifest = work.payload['manifest']
        input_root = Path(work.payload['input_root']).resolve()
        from factorlab.experiments.research_tasks import input_path
        from hashlib import sha256
        for name, expected in work.inputs.items():
            if sha256(input_path(input_root, name).read_bytes()).hexdigest() != expected:
                raise ValueError('Frozen research input changed: '+name)
        staged = stage_inputs(input_root, directory / 'submission', work.inputs)
        manifest_path = staged/('maintenance-'+identity(manifest)+'.json')
        if not manifest_path.exists():
            manifest_path.write_text(encode(manifest)+'\n', encoding='utf-8')
        elif json.loads(manifest_path.read_text(encoding='utf-8')) != manifest:
            raise ValueError('Conflicting research submission')
        attempts = sorted(directory.glob('attempt-*'))
        if self.dispatch is None:
            output = attempts[-1] if attempts else directory/'attempt-000001'
            report = run_batch(manifest_path, output, resume=bool(attempts))
        else:
            output = directory/f'attempt-{len(attempts)+1:06d}'
            report = self.dispatch(manifest_path, output)
        if report['state'] != 'SUCCEEDED':
            raise Retryable('Research Runner outcome: '+report['state'])
        return self.recover(work, directory, operation)
