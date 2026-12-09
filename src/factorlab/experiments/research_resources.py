"""Truthful host resource probes and process-tree measurements for research workers."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
import time
import sys
from threading import Event, Lock, Thread
from time import perf_counter

from factorlab.dataset.partitioned import _require_psutil, directory_bytes
from typing import Any, Callable


@dataclass(frozen=True)
class HostResources:
    physical_cpus: int | None
    logical_cpus: int | None
    total_memory_bytes: int | None
    available_memory_bytes: int | None
    source: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "physical_cpus": self.physical_cpus,
            "logical_cpus": self.logical_cpus,
            "total_memory_bytes": self.total_memory_bytes,
            "available_memory_bytes": self.available_memory_bytes,
            "source": self.source,
        }


def probe_host_resources() -> HostResources:
    """Probe physical CPU and RAM without substituting logical CPU for physical."""
    try:
        import psutil
    except ImportError:
        psutil = None
    if psutil is not None:
        vm = psutil.virtual_memory()
        return HostResources(psutil.cpu_count(logical=False), psutil.cpu_count(logical=True),
                             int(vm.total), int(vm.available), "psutil")
    logical = os.cpu_count()
    total = available = None
    if Path("/proc/meminfo").is_file():
        values = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, _, value = line.partition(":")
            if value.strip().endswith(" kB"):
                values[key] = int(value.split()[0]) * 1024
        total, available = values.get("MemTotal"), values.get("MemAvailable")
    return HostResources(None, logical, total, available, "os.proc" if total is not None else "os")


def physical_cpu_count() -> int | None:
    return probe_host_resources().physical_cpus


def worker_cpu_demand(workers: int, *, blas_threads: int = 1) -> int:
    """Return internal CPU demand; workers and each worker's BLAS threads multiply."""
    if (isinstance(workers, bool) or not isinstance(workers, int) or workers < 1
            or isinstance(blas_threads, bool) or not isinstance(blas_threads, int) or blas_threads < 1):
        raise ValueError("workers and blas_threads must be positive integers")
    return int(workers) * int(blas_threads)


def admitted_workers(requested: int, *, blas_threads: int = 1,
                     physical_cpus: int | None = None) -> int:
    """Cap internal workers to physical CPUs, accounting for BLAS threads."""
    if requested < 1:
        raise ValueError("requested must be positive")
    cpus = physical_cpus if physical_cpus is not None else physical_cpu_count()
    if cpus is None or cpus < 1:
        return requested
    return max(1, min(requested, cpus // max(1, blas_threads)))


def _tree_rss(root_pid: int) -> int | None:
    try:
        import psutil
    except ImportError:
        return None
    try:
        root = psutil.Process(root_pid)
        processes = [root, *root.children(recursive=True)]
        return sum(process.memory_info().rss for process in processes)
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return None


@dataclass
class ResourceMeasurement:
    declared: dict[str, Any]
    measured: dict[str, Any]
    enforced: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {"declared": self.declared, "measured": self.measured, "enforced": self.enforced}


def supervise_process_tree(pid: int, run: Callable[[], Any], *, declared: dict[str, Any] | None = None,
                           interval_seconds: float = 0.1) -> tuple[Any, ResourceMeasurement]:
    """Run and sample a process tree, reporting RSS peak; no pretend memory enforcement."""
    if interval_seconds <= 0:
        raise ValueError("interval_seconds must be positive")
    import threading
    peak = 0
    samples = 0
    cpu_by_process: dict[tuple[int, float], float] = {}
    cpu_baseline: dict[tuple[int, float], float] = {}
    finished = threading.Event()
    started = time.monotonic()

    def sample() -> None:
        nonlocal peak, samples
        while True:
            rss = _tree_rss(pid)
            if rss is not None:
                peak = max(peak, rss)
                samples += 1
                import psutil
                try:
                    root = psutil.Process(pid)
                    for process in [root, *root.children(recursive=True)]:
                        try:
                            key = (process.pid, process.create_time())
                            times = process.cpu_times()
                            cpu = float(times.user + times.system)
                            if samples == 1:
                                cpu_baseline[key] = cpu
                            cpu_by_process[key] = cpu
                        except (psutil.NoSuchProcess, psutil.AccessDenied):
                            continue
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
            if finished.wait(interval_seconds):
                break

    sampler = threading.Thread(target=sample, daemon=True)
    sampler.start()
    try:
        result = run()
    finally:
        finished.set()
        sampler.join()
    measured = {"rss_peak_bytes": peak if samples else None, "rss_samples": samples,
                "cpu_seconds": sum(value - cpu_baseline.get(key, 0.0)
                                   for key, value in cpu_by_process.items()) if samples else None,
                "wall_seconds": time.monotonic() - started,
                "scope": "sampled_process_tree", "includes_short_lived_processes": False,
                "gpu": None, "measurement_supported": samples > 0}
    return result, ResourceMeasurement(dict(declared or {}), measured, {})


__all__ = ["HostResources", "ResourceMeasurement", "admitted_workers", "physical_cpu_count",
           "probe_host_resources", "supervise_process_tree", "worker_cpu_demand"]


def peak_rss_bytes():
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        class Counters(ctypes.Structure):
            _fields_ = [('cb', wintypes.DWORD), ('PageFaultCount', wintypes.DWORD)] + [
                (name, ctypes.c_size_t) for name in ('PeakWorkingSetSize', 'WorkingSetSize',
                'QuotaPeakPagedPoolUsage', 'QuotaPagedPoolUsage', 'QuotaPeakNonPagedPoolUsage',
                'QuotaNonPagedPoolUsage', 'PagefileUsage', 'PeakPagefileUsage')]
        value = Counters()
        value.cb = ctypes.sizeof(value)
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        api = ctypes.WinDLL('psapi', use_last_error=True).GetProcessMemoryInfo
        api.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        if not api(kernel.GetCurrentProcess(), ctypes.byref(value), value.cb):
            raise ctypes.WinError(ctypes.get_last_error())
        return value.PeakWorkingSetSize
    import resource
    import sys
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == 'darwin' else 1024)


@contextmanager
def _cpu_accounting(psutil):
    if sys.platform != 'win32':
        import resource

        def seconds():
            # The parent reaps the pool before the final sample. Group samples also
            # include live workers whose CPU has yet to enter RUSAGE_CHILDREN.
            own = resource.getrusage(resource.RUSAGE_SELF)
            reaped = resource.getrusage(resource.RUSAGE_CHILDREN)
            active = 0.
            for child in psutil.Process().children():
                try:
                    usage = child.cpu_times()
                except psutil.NoSuchProcess:
                    continue
                active += usage.user + usage.system + usage.children_user + usage.children_system
            return own.ru_utime + own.ru_stime + reaped.ru_utime + reaped.ru_stime + active

        yield seconds, 'getrusage self and reaped children, with live children at group boundaries'
        return

    import ctypes
    from ctypes import wintypes

    class BasicAccounting(ctypes.Structure):
        _fields_ = [('user_time', ctypes.c_int64), ('kernel_time', ctypes.c_int64),
                    ('period_user_time', ctypes.c_int64), ('period_kernel_time', ctypes.c_int64),
                    ('page_faults', wintypes.DWORD), ('processes', wintypes.DWORD),
                    ('active_processes', wintypes.DWORD), ('terminated_processes', wintypes.DWORD)]

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    kernel.QueryInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID,
                                                wintypes.DWORD, wintypes.LPVOID)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if not kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess()):
            raise ctypes.WinError(ctypes.get_last_error())

        def seconds():
            counters = BasicAccounting()
            if not kernel.QueryInformationJobObject(job, 1, ctypes.byref(counters), ctypes.sizeof(counters), None):
                raise ctypes.WinError(ctypes.get_last_error())
            return (counters.user_time + counters.kernel_time) / 10_000_000

        yield seconds, 'Windows Job user + kernel time, including exited descendants'
    finally:
        kernel.CloseHandle(job)


class ResourceMonitor:
    """Track study-wide and per-group resources around the existing replay scheduler."""

    def __init__(self):
        self.psutil = _require_psutil()
        self.root = self.psutil.Process()
        self.lock = Lock()
        self.temporary = None
        self.group = None
        self.groups = []

    def _sample(self):
        with self.lock:
            peak_rss = 0
            for process in [self.root, *self.root.children(recursive=True)]:
                try:
                    peak_rss += process.memory_info().rss
                except self.psutil.NoSuchProcess:
                    # A Git or worker process can exit between enumeration and sampling.
                    continue
            disk = directory_bytes(self.temporary) if self.temporary is not None else 0
            for measurement in (self.overall, self.group):
                if measurement is not None:
                    measurement['peak_tree_rss_bytes'] = max(measurement['peak_tree_rss_bytes'], peak_rss)
                    measurement['peak_temporary_disk_bytes'] = max(measurement['peak_temporary_disk_bytes'], disk)

    @contextmanager
    def measure(self):
        self.started = perf_counter()
        self.overall = dict(peak_tree_rss_bytes=0, peak_temporary_disk_bytes=0,
                            groups=self.groups, sample_interval_seconds=0.1,
                            startup_wall_seconds=None, startup_tree_cpu_seconds=None)
        stop = Event()

        def sample_until_stop():
            while not stop.wait(self.overall['sample_interval_seconds']):
                self._sample()

        with _cpu_accounting(self.psutil) as (self.cpu_seconds, method):
            self.cpu_start = self.cpu_seconds()
            self._sample()
            thread = Thread(target=sample_until_stop, daemon=True)
            thread.start()
            try:
                yield self.overall
            finally:
                stop.set()
                thread.join()
                self._sample()
                self.overall.update(wall_seconds=perf_counter()-self.started,
                                    tree_cpu_seconds=self.cpu_seconds()-self.cpu_start,
                                    cpu_measurement=method)

    @contextmanager
    def observe(self, model, size, temporary, output):
        started, cpu = perf_counter(), self.cpu_seconds()
        if not self.groups:
            self.overall.update(startup_wall_seconds=started-self.started,
                                startup_tree_cpu_seconds=cpu-self.cpu_start)
        initial_evidence = directory_bytes(output)
        group = dict(model=model, size=size, peak_tree_rss_bytes=0, peak_temporary_disk_bytes=0)
        with self.lock:
            self.temporary = temporary
            self.group = group
        self._sample()
        complete = False
        try:
            yield
            complete = True
        finally:
            self._sample()
            group.update(complete=complete, wall_seconds=perf_counter()-started,
                         tree_cpu_seconds=self.cpu_seconds()-cpu,
                         additional_evidence_bytes=max(0, directory_bytes(output)-initial_evidence))
            with self.lock:
                self.group = None
            self.groups.append(group)
