"""Run offline execution workloads inside a Windows 2-CPU/1-GiB Job Object.

Run from the checkout: python -m tools.evidence.p16_capacity
The child inherits the job's aggregate committed-memory limit and CPU affinity.
"""
import ctypes
from ctypes import wintypes as W
import json
import os
import subprocess
import sys
import time

import psutil


class BasicLimits(ctypes.Structure):
    _fields_ = [('process_time', ctypes.c_longlong), ('job_time', ctypes.c_longlong),
                ('flags', W.DWORD), ('minimum_working_set', ctypes.c_size_t),
                ('maximum_working_set', ctypes.c_size_t), ('active_processes', W.DWORD),
                ('affinity', ctypes.c_size_t), ('priority', W.DWORD), ('scheduling', W.DWORD)]


class IoCounters(ctypes.Structure):
    _fields_ = [(name, ctypes.c_ulonglong) for name in
                ('read_ops', 'write_ops', 'other_ops', 'read_bytes', 'write_bytes', 'other_bytes')]


class ExtendedLimits(ctypes.Structure):
    _fields_ = [('basic', BasicLimits), ('io', IoCounters),
                ('process_memory', ctypes.c_size_t), ('job_memory', ctypes.c_size_t),
                ('peak_process_memory', ctypes.c_size_t), ('peak_job_memory', ctypes.c_size_t)]


class Accounting(ctypes.Structure):
    _fields_ = [(name, ctypes.c_longlong) for name in
                ('user_time', 'kernel_time', 'period_user_time', 'period_kernel_time')] + [
                (name, W.DWORD) for name in
                ('page_faults', 'total_processes', 'active_processes', 'terminated_processes')]


def main():
    if sys.platform != 'win32':
        raise SystemExit('Use Linux cgroup MemoryMax=1G and AllowedCPUs for this workload on Linux')
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, W.LPCWSTR]
    kernel.CreateJobObjectW.restype = W.HANDLE
    kernel.SetInformationJobObject.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [W.HANDLE, W.HANDLE]
    kernel.GetCurrentProcess.restype = W.HANDLE
    kernel.QueryInformationJobObject.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD, ctypes.c_void_p]
    kernel.CloseHandle.argtypes = [W.HANDLE]
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    cpus = psutil.Process().cpu_affinity()[:2]
    limits = ExtendedLimits()
    limits.basic.flags = 0x200 | 0x10  # JOB_MEMORY | AFFINITY
    limits.basic.affinity = sum(1 << cpu for cpu in cpus)
    limits.job_memory = 1024 ** 3
    if not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
        raise ctypes.WinError(ctypes.get_last_error())
    if not kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess()):
        raise ctypes.WinError(ctypes.get_last_error())
    started = time.perf_counter()
    before = psutil.Process().memory_info().rss
    command = [sys.executable, '-m', 'pytest', '-q',
        'tests/trading/test_futures_capacity.py',
        'tests/trading/test_futures_signed_portfolio.py',
        'tests/trading/test_futures_intervention_reconciliation.py',
        'tests/integrations/test_p16_force_orders.py',
        'tests/integrations/test_demo_signed_portfolio.py',
        'tests/integrations/test_demo_market_capital_budget.py',
        'tests/integrations/test_p16_instance_market.py',
        'tests/integrations/test_p16_intervention_facts.py',
        'tests/integrations/test_strategy_management_v2.py::test_two_instances_load_decide_and_recover_independently']
    if '--soak' in sys.argv[1:]:
        command = [sys.executable, '-m', 'tools.evidence.p16_soak']
        os.environ['PYTHONPATH'] = os.pathsep.join(os.path.abspath(path) for path in
            ('src', 'tests/integrations', 'tests/trading'))
    result = subprocess.run(command, env=dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD='1'))
    if not kernel.QueryInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits), None):
        raise ctypes.WinError(ctypes.get_last_error())
    accounting = Accounting()
    if not kernel.QueryInformationJobObject(job, 1, ctypes.byref(accounting), ctypes.sizeof(accounting), None):
        raise ctypes.WinError(ctypes.get_last_error())
    print(json.dumps(dict(scope='offline_windows_job_not_cloud_coexistence', cpus=cpus,
        user_cpu_seconds=accounting.user_time / 10_000_000,
        kernel_cpu_seconds=accounting.kernel_time / 10_000_000,
        total_processes=accounting.total_processes,
        memory_limit_bytes=limits.job_memory, peak_process_commit_bytes=limits.peak_process_memory,
        peak_job_commit_bytes=limits.peak_job_memory, coordinator_rss_before_bytes=before,
        coordinator_rss_after_bytes=psutil.Process().memory_info().rss,
        elapsed_seconds=time.perf_counter() - started, exit_code=result.returncode)), flush=True)
    kernel.CloseHandle(job)
    raise SystemExit(result.returncode)


if __name__ == '__main__':
    main()
