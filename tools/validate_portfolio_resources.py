"""Run installed portfolio validation in a two-CPU, 1-GiB Windows process-tree job."""
import argparse
import ctypes
from ctypes import wintypes
import json
import runpy
from pathlib import Path
import sys
import time

import psutil

class BasicLimits(ctypes.Structure):
    _fields_ = [('process_time', ctypes.c_int64), ('job_time', ctypes.c_int64),
                ('flags', wintypes.DWORD), ('minimum_working_set', ctypes.c_size_t),
                ('maximum_working_set', ctypes.c_size_t), ('active_processes', wintypes.DWORD),
                ('affinity', ctypes.c_size_t), ('priority', wintypes.DWORD), ('scheduling', wintypes.DWORD)]


class IOCounters(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint64) for name in
                ('read_operations', 'write_operations', 'other_operations', 'read_bytes', 'write_bytes', 'other_bytes')]


class ExtendedLimits(ctypes.Structure):
    _fields_ = [('basic', BasicLimits), ('io', IOCounters), ('process_memory_limit', ctypes.c_size_t),
                ('job_memory_limit', ctypes.c_size_t), ('peak_process_memory', ctypes.c_size_t),
                ('peak_job_memory', ctypes.c_size_t)]


def main():
    parser = argparse.ArgumentParser(description=__doc__, add_help=False)
    parser.add_argument('--resource-output', type=Path, required=True)
    parser.add_argument('--validator-script', type=Path,
                        default=Path(__file__).with_name('validate_portfolio_packages.py'))
    args, forwarded = parser.parse_known_args()
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    kernel.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
    kernel.QueryInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID,
                                                wintypes.DWORD, wintypes.LPVOID)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    process = psutil.Process()
    affinity = process.cpu_affinity()[:2]
    process.cpu_affinity(affinity)
    limit = 1024 ** 3
    settings = ExtendedLimits()
    settings.basic.flags = 0x200  # JOB_OBJECT_LIMIT_JOB_MEMORY
    settings.job_memory_limit = limit
    started = time.perf_counter()

    def write_report(outcome, error):
        measured = ExtendedLimits()
        if not kernel.QueryInformationJobObject(job, 9, ctypes.byref(measured), ctypes.sizeof(measured), None):
            raise ctypes.WinError(ctypes.get_last_error())
        report = dict(platform=sys.platform, logical_cpus=len(affinity), cpu_affinity=affinity,
                      outcome=outcome, error=error, validator_script=str(args.validator_script),
                      job_commit_limit_bytes=limit, peak_tree_committed_bytes=measured.peak_job_memory,
                      peak_single_process_committed_bytes=measured.peak_process_memory,
                      host_peak_working_set_bytes=process.memory_info().peak_wset,
                      scope='validation host and inherited fresh workers; includes exited workers',
                      measurement='Windows Job peak committed memory, not sampled RSS',
                      wall_seconds=time.perf_counter() - started)
        args.resource_output.write_text(json.dumps(report, indent=2), encoding='utf-8')
        print(json.dumps(report), flush=True)

    try:
        if not kernel.SetInformationJobObject(job, 9, ctypes.byref(settings), ctypes.sizeof(settings)):
            raise ctypes.WinError(ctypes.get_last_error())
        if not kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess()):
            raise ctypes.WinError(ctypes.get_last_error())
        script = args.validator_script.resolve(strict=True)
        sys.argv = [str(script), *forwarded]
        sys.path.insert(0, str(script.parent))
        try:
            runpy.run_path(str(script), run_name='__main__')
        except BaseException as error:
            write_report('failed', f'{type(error).__name__}: {error}')
            raise
        write_report('passed', None)
    finally:
        kernel.CloseHandle(job)



if __name__ == '__main__':
    main()
