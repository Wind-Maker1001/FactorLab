"""Truthful host resource probes and process-tree measurements for research workers."""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import time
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
