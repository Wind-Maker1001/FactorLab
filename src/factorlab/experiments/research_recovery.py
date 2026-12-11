"""Task recovery from immutable lifecycle receipts; no separate recovery store."""
from contextlib import contextmanager
from dataclasses import dataclass
from importlib import metadata
from importlib.resources import files
from pathlib import Path
import re

from factorlab.dataset.identity import file_hash, json_hash
from factorlab.experiments.lifecycle import artifact_receipt, source_receipts
from factorlab.experiments.research_tasks import input_path, relative_path
from factorlab.experiments.tracker import ExperimentTracker
from factorlab.strategies.controller_lock import controller_lock


def installed_identity(provenance):
    """Bind build metadata and the installed package's actual Python sources."""
    return dict(build=provenance, sources=source_receipts(Path(str(files('factorlab')))))


def workload_identity(name):
    """Bind external provider builds and validated worker pins before recovery."""
    from packaging.requirements import Requirement
    from factorlab.experiments.research_tasks import ENTRIES
    from factorlab.experiments.workload_registry import installed_workloads

    if name in ENTRIES:
        return None
    workload = installed_workloads()[name]
    requirements = {}
    for text in workload.requirements:
        requirement = Requirement(text)
        actual = metadata.version(requirement.name)
        if actual not in requirement.specifier:
            raise ValueError('Unsatisfied workload worker requirement: ' + text)
        requirements[text] = actual
    for entry in metadata.entry_points(group='factorlab.workloads'):
        if name in entry.load()():
            distribution = entry.dist
            return dict(entry_point=dict(name=entry.name, value=entry.value),
                        distribution=dict(name=distribution.metadata['Name'],
                                          version=distribution.version,
                                          record=distribution.read_text('RECORD'),
                                          direct_url=distribution.read_text('direct_url.json')),
                        requirements=requirements)


def task_identity(task, manifest, manifest_path, installed_code, identities):
    provider = workload_identity(task['entry'])
    if provider is not None:
        installed_code = dict(factorlab=installed_code, workload=provider)
    inputs = {}
    for name, value in task['inputs'].items():
        path = input_path(Path(manifest_path).parent, value)
        if path not in identities:
            identities[path] = file_hash(path)
        inputs[name] = dict(path=value, sha256=identities[path])
    return dict(schema_version=1, task_ids=[item['id'] for item in manifest['tasks']],
                sha256=json_hash(dict(task=task, manifest=manifest, inputs=inputs,
                                      installed_code=installed_code)))


@contextmanager
def batch_ownership(output):
    """Hold across recovery, task execution, state publication and bundling."""
    output = Path(output).resolve()
    with controller_lock(output / 'tracker', 'research-batch') as acquired:
        if not acquired:
            raise RuntimeError('Research batch already has an active owner')
        yield


def declared_receipts(directory, names):
    directory = Path(directory).resolve()
    receipts = {}
    for name in names:
        path = directory
        for part in relative_path(name).parts:
            path = path / part
            if path.is_symlink():
                raise ValueError('Declared outputs cannot be symbolic links: ' + name)
        if not path.is_file():
            raise FileNotFoundError('Declared output was not produced: ' + name)
        receipts[name] = artifact_receipt(path)
    return receipts


@dataclass(frozen=True)
class TaskAttempt:
    attempt_id: str
    directory: Path
    outcome: dict | None = None
    reused: bool = False
    orphaned_attempts: tuple = ()


def task_attempt(output, task, identity, *, resume=False):
    """Select under batch_ownership; caller creates the directory and start receipt.

    Missing or modified outputs trigger a new attempt, never mutation of old
    evidence. Orphaned starts remain RUNNING evidence of interrupted execution.
    """
    output = Path(output).resolve()
    tracker = ExperimentTracker(output / 'tracker')
    task_id = task['id']
    pattern = re.compile(re.escape(task_id) + r'(?:-attempt-([2-9][0-9]*|1[0-9]+))?\Z')
    attempts = {}
    for root, suffix in ((output, ''), (tracker.root / 'experiments', '.json'),
                         (tracker.root / 'runs', '.json')):
        for path in root.iterdir():
            name = path.name
            if suffix:
                if not name.endswith(suffix):
                    continue
                name = name[:-len(suffix)]
                if (root.name == 'runs' and name.endswith('-start')
                        and name not in identity['task_ids']):
                    name = name[:-6]
            if name != task_id and name in identity['task_ids']:
                continue
            match = pattern.fullmatch(name)
            if match:
                attempts[int(match.group(1) or 1)] = name
    if attempts and not resume:
        raise FileExistsError('Task already has execution evidence: ' + task_id)
    orphaned = []
    reusable = None
    for number, identifier in sorted(attempts.items()):
        start_path = tracker.root / 'runs' / (identifier + '-start.json')
        end_path = tracker.root / 'runs' / (identifier + '.json')
        if not start_path.is_file():
            continue
        start = tracker.get_run(identifier + '-start')['payload']['run']
        validation = start['validation']
        previous_identity = validation.get('recovery_identity')
        if previous_identity is not None and previous_identity != identity:
            raise ValueError('Research resume identity differs for task: ' + task_id)
        if not end_path.is_file():
            orphaned.append(identifier)
            continue
        end = tracker.get_run(identifier)['payload']['run']
        terminal = end['validation']
        if (previous_identity != identity or end['status'] != 'SUCCEEDED'
                or terminal.get('recovery_identity') != identity
                or terminal.get('declared_outputs') != task['outputs']
                or terminal.get('outcome', {}).get('state') != 'SUCCEEDED'):
            continue
        directory = output / identifier
        if (validation.get('results_directory') != str(directory.resolve())
                or terminal.get('results_directory') != str(directory.resolve())):
            raise ValueError('Research receipt directory differs: ' + identifier)
        try:
            actual = declared_receipts(directory, task['outputs'])
        except (FileNotFoundError, ValueError):
            continue
        if actual != terminal.get('declared_output_receipts'):
            continue
        # Verify ancillary receipts too: report/status/environment are evidence,
        # not just the workload's declared numerical outputs.
        valid = True
        for receipt in end['artifacts'].values():
            if 'sha256' not in receipt:
                continue
            path = Path(receipt['path'])
            if (not path.is_relative_to(directory) or path.is_symlink()
                    or not path.is_file() or file_hash(path) != receipt['sha256']):
                valid = False
                break
        if valid:
            outcome = dict(terminal['outcome'])
            outcome['tracker'] = dict(experiment_id=identifier, run_id=identifier, store='tracker')
            reusable = TaskAttempt(identifier, directory, outcome, True)
    if reusable is not None:
        return TaskAttempt(reusable.attempt_id, reusable.directory, reusable.outcome,
                           True, tuple(orphaned))
    number = max(attempts, default=0) + 1
    identifier = task_id if number == 1 else task_id + '-attempt-' + str(number)
    while identifier != task_id and identifier in identity['task_ids']:
        number += 1
        identifier = task_id + '-attempt-' + str(number)
    return TaskAttempt(identifier, output / identifier, orphaned_attempts=tuple(orphaned))
