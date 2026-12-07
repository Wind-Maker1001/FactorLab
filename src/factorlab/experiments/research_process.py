"""Bounded research subprocesses, including their benchmark descendants."""
from contextlib import contextmanager
from pathlib import Path
import os
import signal
import subprocess
from time import monotonic


@contextmanager
def gpu_window(index):
    from factorlab.strategies.controller_lock import controller_lock
    root = Path.home()/'.cache/factorlab'
    root.mkdir(parents=True, exist_ok=True)
    with controller_lock(root/'research-gpu', str(index)) as acquired:
        if not acquired:
            raise RuntimeError('Another research task owns this GPU measurement window')
        yield


def run_process(command, *, timeout, cancel=None, resource_path=None, declared_resources=None, **kwargs):
    options = ({'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == 'nt'
               else {'start_new_session': True})
    with subprocess.Popen(command, **options, **kwargs) as process:
        if resource_path is None:
            return _wait_process(process, command, timeout, cancel)
        from factorlab.experiments.research_resources import supervise_process_tree
        from factorlab.experiments.research_batch import save
        def supervised():
            try:
                return _wait_process(process, command, timeout, cancel), None
            except BaseException as exc:
                return None, exc
        (code, error), resources = supervise_process_tree(
            process.pid, supervised, declared=declared_resources)
        resources.enforced.update(timeout_seconds=timeout, process_tree_termination=True,
                                  host_memory_limit=False, gpu_device_memory_limit=False)
        save(Path(resource_path), resources.as_dict())
        if error is not None:
            raise error
        return code


def _wait_process(process, command, timeout, cancel):
        try:
            if cancel is None:
                return process.wait(timeout=timeout)
            deadline = monotonic() + timeout
            while True:
                if cancel.is_set():
                    raise InterruptedError('Research execution interrupted')
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(command, timeout)
                try:
                    return process.wait(timeout=min(.2, remaining))
                except subprocess.TimeoutExpired:
                    continue
        except BaseException:
            if os.name == 'nt':
                # taskkill traverses the Windows process tree, unlike Popen.kill().
                subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            else:
                import psutil
                try:
                    descendants = psutil.Process(process.pid).children(recursive=True)
                except psutil.NoSuchProcess:
                    descendants = []
                for child in reversed(descendants):
                    try:
                        child.kill()
                    except psutil.NoSuchProcess:
                        pass  # Descendants may finish while the timeout is handled.
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass  # Completion can race expiry of the parent's deadline.
            process.wait()
            raise
