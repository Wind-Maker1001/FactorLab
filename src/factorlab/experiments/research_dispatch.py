"""Dispatch registered tasks into independent local and bounded Colab lanes."""
from factorlab.experiments.workload_registry import workload_scope

from concurrent.futures import ThreadPoolExecutor, as_completed
from contextvars import copy_context
from copy import deepcopy
from importlib.resources import files
import json
import os
from pathlib import Path, PureWindowsPath
import shutil
import subprocess
import sys
from threading import Event
from time import monotonic, time

from factorlab._filesystem import save
from factorlab.experiments.research_batch import run_batch, unpack_results
from factorlab.experiments.research_selection import ResourceRefusal, probe_resources, select_task
from factorlab.experiments.research_tasks import input_path, load_manifest
from factorlab.experiments.research_workloads import admission_task


def wsl_path(path):
    path = PureWindowsPath(str(path))
    if not path.is_absolute() or len(path.drive) != 2 or path.drive[1] != ':':
        raise ValueError('WSL bridge requires an absolute Windows drive path')
    return '/mnt/' + path.drive[0].lower() + '/' + '/'.join(path.parts[1:])


def stage(manifest, selected, root, source):
    root.mkdir()
    derived = deepcopy(manifest)
    derived['tasks'] = selected
    for task in selected:
        for name in task['inputs'].values():
            if name == 'manifest.json':
                raise ValueError('Input conflicts with staged manifest.json')
            origin = input_path(source, name)
            target = root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.exists():
                shutil.copyfile(origin, target)
    path = root / 'manifest.json'
    save(path, derived)
    return path


def collect_cloud(job, destination):
    """Publish a fully unpacked collection without modifying issued receipts."""
    result = {}
    if (job / 'job.json').is_file():
        result['controller'] = json.loads((job / 'job.json').read_text(encoding='utf-8'))
    source = job / 'results'
    if (source / 'report.json').is_file() and (source / 'samples.npz').is_file():
        temporary = destination.with_name(destination.name + '-collecting')
        if temporary.exists():
            # Only this unpublished extraction is disposable, never task evidence.
            shutil.rmtree(temporary)
        if destination.exists():
            result['batch'] = json.loads((destination / 'report.json').read_text(encoding='utf-8'))
        else:
            batch = unpack_results(source, temporary)
            save(temporary / 'report.json', batch)
            temporary.rename(destination)
            result['batch'] = batch
    return result


@workload_scope()
def dispatch(manifest_path, output, wheel=None, cloud=None, wsl_distro=None,
             controller_python=None, colab_executable='colab', gpu='L4', *,
             parallel=False, resume=False, campaign_root=None, campaign_budget_cu=None):
    from factorlab.experiments.research_recovery import batch_ownership
    output = Path(output).resolve()
    if not resume:
        output.mkdir(parents=True, exist_ok=False)
    with batch_ownership(output):
        return _dispatch(manifest_path, output, wheel, cloud, wsl_distro,
                         controller_python, colab_executable, gpu, parallel=parallel,
                         resume=resume, campaign_root=campaign_root, campaign_budget_cu=campaign_budget_cu)


def _dispatch(manifest_path, output, wheel, cloud, wsl_distro,
              controller_python, colab_executable, gpu, *,
              parallel, resume, campaign_root, campaign_budget_cu):
    manifest_path = Path(manifest_path).resolve()
    manifest = load_manifest(manifest_path)
    output = Path(output).resolve()
    journal = output / 'state.json'
    if resume:
        previous = json.loads(journal.read_text(encoding='utf-8'))
        if previous['manifest'] != manifest:
            raise ValueError('Dispatch manifest changed; use a new dispatch directory')
        if previous['parallel'] != parallel:
            raise ValueError('Resume must retain dispatch execution mode')
    else:
        previous = None
    started = monotonic()
    consumed = previous.get('elapsed_seconds', 0.) if previous else 0.
    if previous and previous['state'] == 'RUNNING':
        consumed += time() - previous['attempt_started_at']
    duration = manifest['timeout_seconds'] - consumed
    cancel = Event()
    report = dict(state='RUNNING', manifest=manifest, parallel=parallel, placements=[],
                  attempt_started_at=time(), elapsed_seconds=consumed,
                  local={'state': 'NOT_STARTED'}, cloud={'state': 'NOT_STARTED'})
    save(journal, report)
    groups = {'local': [], 'cloud': []}
    try:
        for task in manifest['tasks']:
            if previous:
                chosen = next(p['selection'] for p in previous['placements'] if p['id'] == task['id'])
            elif task['device'] == 'colab':
                chosen = {'device': 'colab', 'reason': 'explicit Colab; controller validates live account'}
            else:
                metadata = dict(cloud, budget_cu=manifest['budget_cu']) if cloud is not None else None
                try:
                    chosen = select_task(admission_task(task, manifest_path.parent),
                        probe_resources(include_gpu=task['device'] != 'cpu'), metadata)
                except ResourceRefusal as exc:
                    chosen = dict(device=task['device'] if task['device'] != 'auto' else 'cpu',
                                  reason=str(exc), admission='REFUSED')
                if chosen['device'] == 'colab' and (not metadata or metadata.get('authorized') is not True):
                    raise ValueError('Automatic Colab placement requires authorization')
            groups['cloud' if chosen['device'] == 'colab' else 'local'].append(dict(task, device=chosen['device']))
            report['placements'].append(dict(id=task['id'], selection=chosen))
        if groups['cloud'] and wheel is None:
            raise ValueError('A built wheel is required for Colab dispatch')
        if groups['cloud'] and os.name == 'nt' and not wsl_distro:
            raise ValueError('Windows Colab dispatch requires an explicit WSL distribution')
        job = (Path(previous['cloud']['job']) if previous and 'job' in previous['cloud'] else
               Path(campaign_root).resolve() / output.name if campaign_root is not None else output / 'cloud-job')
        next_job = None
        if previous and previous['cloud'].get('pending_job'):
            pending_job = Path(previous['cloud']['pending_job'])
            pending_job.parent.mkdir(parents=True, exist_ok=True)
            pending_job.with_suffix('.cancel').touch()
            if (pending_job / 'job.json').is_file():
                job = pending_job
            else:
                # Retire an uncertain launch identity; a late controller cannot allocate it.
                next_job = pending_job.with_name(pending_job.name + '-resume')
        if resume and groups['cloud']:
            job.parent.mkdir(parents=True, exist_ok=True)
            job.with_suffix('.cancel').touch()
            if not (job / 'job.json').is_file():
                job = next_job or job.with_name(job.name + '-resume')
                next_job = None
        pending_job = next_job or job.with_name(job.name + '-resume')
        if groups['cloud']:
            report['cloud'].update(job=str(job), pending_job=str(pending_job))
        if resume:
            from factorlab.dataset.identity import file_hash
            for key in groups:
                staged = output / (key + '-input')
                if not (staged / 'manifest.json').is_file():
                    continue
                for task in groups[key]:
                    for name in task['inputs'].values():
                        if file_hash(input_path(manifest_path.parent, name)) != file_hash(input_path(staged, name)):
                            raise ValueError('Dispatch input changed: ' + name)
        save(journal, report)

        def local_lane():
            path = output / 'local-input/manifest.json'
            if not path.is_file():
                if path.parent.exists():
                    shutil.rmtree(path.parent)
                path = stage(manifest, groups['local'], path.parent, manifest_path.parent)
            options = dict(timeout=duration - (monotonic() - started))
            if parallel:
                options['cancel'] = cancel
            if resume and (output / 'local/manifest.json').is_file():
                options['resume'] = True
            return run_batch(path, output / 'local', **options)

        def cloud_lane():
            remaining = duration - (monotonic() - started)
            translate = wsl_path if os.name == 'nt' else lambda path: str(path)
            controller = Path(str(files('factorlab').joinpath('resources/colab_job.py')))
            prefix = [controller_python or ('python3' if os.name == 'nt' else sys.executable), translate(controller)]
            if os.name == 'nt':
                prefix = ['wsl.exe', '--distribution', wsl_distro, '--exec', *prefix]
            result = dict(state='RUNNING', job=str(job), pending_job=str(pending_job))
            if resume and (job / 'job.json').exists():
                # Recovery collects/releases the original allocation; never resubmit it.
                command = [*prefix, 'recover', '--job', translate(job), '--colab', colab_executable]
            else:
                if remaining <= 120:
                    return dict(state='NOT_STARTED', reason='DISPATCH_TIME_BUDGET')
                path = output / 'cloud-input/manifest.json'
                if not path.is_file():
                    if path.parent.exists():
                        shutil.rmtree(path.parent)
                    path = stage(dict(manifest, timeout_seconds=remaining), groups['cloud'],
                                 path.parent, manifest_path.parent)
                command = [*prefix, 'submit', '--wait', '--job', translate(job),
                    '--wheel', translate(Path(wheel).resolve()), '--manifest', translate(path),
                    '--colab', colab_executable, '--gpu', gpu]
                if campaign_root is not None:
                    command.extend(['--campaign-root', translate(Path(campaign_root).resolve()),
                                    '--campaign-budget-cu', str(campaign_budget_cu)])
            if cancel.is_set():
                return dict(state='INTERRUPTED', job=str(job))
            try:
                subprocess.run(command, check=True, timeout=max(.001, remaining) + 150)
                result['state'] = 'FAILED'
                result['reason'] = 'NO_COLLECTED_BATCH'
                result['controller_completed'] = True
            except (OSError, subprocess.SubprocessError) as exc:
                result.update(state='FAILED', error=f'{type(exc).__name__}: {exc}')
            finally:
                destination = output / ('cloud' if job.name in (output.name, 'cloud-job')
                                        else job.name + '-results')
                result.update(collect_cloud(job, destination))
                if 'batch' in result and result.get('controller_completed'):
                    result['state'] = result['batch']['state']
                elif (result.get('batch', {}).get('state') in ('SUCCEEDED', 'PARTIAL')
                      and result.get('controller', {}).get('released') is True
                      and result.get('controller', {}).get('budget_state') == 'settled'):
                    result['state'] = 'PARTIAL'
            if (resume and result.get('batch', {}).get('state') != 'SUCCEEDED'
                    and result.get('controller', {}).get('released') is True
                    and result.get('controller', {}).get('budget_state') == 'settled'
                    and duration - (monotonic() - started) > 120 and not cancel.is_set()):
                path = output / 'cloud-input/manifest.json'
                command = [*prefix, 'submit', '--wait', '--job', translate(pending_job),
                    '--wheel', translate(Path(wheel).resolve()), '--manifest', translate(path),
                    '--colab', colab_executable, '--gpu', gpu,
                    '--lifecycle-timeout', str(duration - (monotonic() - started))]
                if (job / 'results/report.json').is_file() and (job / 'results/samples.npz').is_file():
                    command.extend(['--resume-from', translate(job / 'results')])
                if campaign_root is not None:
                    command.extend(['--campaign-root', translate(Path(campaign_root).resolve()),
                                    '--campaign-budget-cu', str(campaign_budget_cu)])
                original = result
                result = dict(state='FAILED', job=str(pending_job), previous=original)
                try:
                    subprocess.run(command, check=True,
                        timeout=max(.001, duration - (monotonic() - started)) + 150)
                    result['controller_completed'] = True
                except (OSError, subprocess.SubprocessError) as exc:
                    result['error'] = f'{type(exc).__name__}: {exc}'
                finally:
                    result.update(collect_cloud(pending_job, output / (pending_job.name + '-results')))
                    if result.get('controller_completed') and 'batch' in result:
                        result['state'] = result['batch']['state']
            return result

        lanes = {key: action for key, action in (('local', local_lane), ('cloud', cloud_lane)) if groups[key]}
        def execute(action):
            try:
                return action()
            except Exception as exc:
                return dict(state='FAILED', error=f'{type(exc).__name__}: {exc}')
        if parallel:
            with ThreadPoolExecutor(max_workers=2, thread_name_prefix='research-dispatch') as executor:
                pending = {executor.submit(copy_context().run, execute, action): key
                           for key, action in lanes.items()}
                for key in lanes:
                    report[key].update(state='RUNNING')
                save(journal, report)
                try:
                    for future in as_completed(pending):
                        report[pending[future]] = future.result()
                        save(journal, report)
                except BaseException:
                    cancel.set()
                    if groups['cloud']:
                        job.parent.mkdir(parents=True, exist_ok=True)
                        job.with_suffix('.cancel').touch()
                        pending_job.with_suffix('.cancel').touch()
                        if (pending_job / 'job.json').is_file():
                            job = pending_job
                    if groups['cloud'] and (job / 'job.json').is_file():
                        controller = Path(str(files('factorlab').joinpath('resources/colab_job.py')))
                        translate = wsl_path if os.name == 'nt' else lambda path: str(path)
                        command = [controller_python or ('python3' if os.name == 'nt' else sys.executable),
                                   translate(controller), 'cancel', '--job', translate(job)]
                        if os.name == 'nt':
                            command = ['wsl.exe', '--distribution', wsl_distro, '--exec', *command]
                        try:
                            subprocess.run(command, check=True, timeout=180)
                        except (OSError, subprocess.SubprocessError) as exc:
                            report['cloud']['cancellation_error'] = f'{type(exc).__name__}: {exc}'
                    raise
        else:
            for key, action in lanes.items():
                report[key] = dict(state='RUNNING')
                save(journal, report)
                report[key] = execute(action)
                save(journal, report)
    except BaseException as exc:
        report['error'] = f'{type(exc).__name__}: {exc}'
        raise
    finally:
        active = [report[key]['state'] for key in ('local', 'cloud') if groups[key]]
        report['state'] = ('FAILED' if 'error' in report else
            'SUCCEEDED' if active and all(s == 'SUCCEEDED' for s in active) else
            'PARTIAL' if any(s in ('SUCCEEDED', 'PARTIAL') for s in active) else 'FAILED')
        report['elapsed_seconds'] = consumed + monotonic() - started
        save(journal, report)
    return report
