"""Shared immutable start/terminal receipts, without owning research execution."""
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

from factorlab.dataset.identity import file_hash
from factorlab.experiments.provenance import capture_provenance
from factorlab.experiments.tracker import _id


def source_receipts(repo_root):
    root = Path(repo_root).resolve()
    source = root / 'src/factorlab'
    if source.is_dir():
        return {p.relative_to(root).as_posix(): file_hash(p)
                for p in sorted(source.rglob('*.py'))}
    package = files('factorlab')
    receipts = {}

    def collect(directory, prefix):
        for entry in sorted(directory.iterdir(), key=lambda item: item.name):
            name = prefix + entry.name
            if entry.is_dir():
                collect(entry, name + '/')
            elif entry.name.endswith('.py'):
                from hashlib import sha256
                receipts[name] = sha256(entry.read_bytes()).hexdigest()

    collect(package, 'src/factorlab/')
    return receipts


def capture_run_provenance(repo_root, *, source_identity=False):
    provenance = capture_provenance(repo_root)
    if source_identity:
        provenance['code']['source_sha256'] = source_receipts(repo_root)
    return provenance


def artifact_receipt(path):
    path = Path(path).resolve()
    return dict(path=str(path), sha256=file_hash(path))


def artifact_receipts(output, *, recursive=False):
    """Hash external result files; keys are paths relative to the result directory."""
    root = Path(output).resolve()
    paths = root.rglob('*') if recursive else root.iterdir()
    return {p.relative_to(root).as_posix(): artifact_receipt(p)
            for p in sorted(paths) if p.is_file()}


def reserve_run(tracker, run_id):
    """Reject occupied start or terminal IDs before executing a workload."""
    for identifier in (run_id, run_id + '-start'):
        _id(identifier)
        if (tracker.root / 'runs' / (identifier + '.json')).exists():
            raise FileExistsError(identifier)


@dataclass(frozen=True)
class ExperimentLifecycle:
    tracker: object
    experiment_id: str
    run_id: str
    provenance: dict
    command: list
    qualification: str

    def finish(self, *, status, validation=None, prediction_metrics=None,
               portfolio_metrics=None, artifacts=None, environment=None):
        provenance = dict(self.provenance)
        if environment is not None:
            provenance['environment'] = environment
        return self.tracker.append_run(self.experiment_id, self.run_id,
            **provenance, command=self.command, status=status,
            qualification=self.qualification, validation=validation,
            prediction_metrics=prediction_metrics, portfolio_metrics=portfolio_metrics,
            artifacts=artifacts)


def start_run(tracker, experiment_id, run_id, definition, *, provenance, command,
              qualification='UNKNOWN', validation=None, reuse_experiment=False):
    """Bind a definition and publish RUNNING; callers own execution and failure policy."""
    reserve_run(tracker, run_id)
    _id(experiment_id)
    if reuse_experiment and (tracker.root / 'experiments' / (experiment_id + '.json')).exists():
        if tracker.get_experiment(experiment_id)['payload'] != definition:
            raise ValueError('existing experiment definition differs')
    else:
        tracker.create_experiment(experiment_id, definition)
    tracker.append_run(experiment_id, run_id + '-start', **provenance,
        command=list(command), status='RUNNING', qualification=qualification,
        validation=validation)
    return ExperimentLifecycle(tracker, experiment_id, run_id, provenance,
        list(command), qualification)
