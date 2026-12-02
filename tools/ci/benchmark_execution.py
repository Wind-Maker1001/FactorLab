"""Run one Windows benchmark under job-wide CPU and peak commit accounting."""
import argparse
import ctypes
from ctypes import wintypes
import json
from pathlib import Path
import subprocess
import time

CREATE_SUSPENDED = 0x00000004


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [(name, ctypes.c_ulonglong) for name in (
        'ReadOperationCount', 'WriteOperationCount', 'OtherOperationCount',
        'ReadTransferCount', 'WriteTransferCount', 'OtherTransferCount')]


class BASIC_LIMIT(ctypes.Structure):
    _fields_ = [('PerProcessUserTimeLimit', ctypes.c_longlong),
                ('PerJobUserTimeLimit', ctypes.c_longlong), ('LimitFlags', wintypes.DWORD),
                ('MinimumWorkingSetSize', ctypes.c_size_t), ('MaximumWorkingSetSize', ctypes.c_size_t),
                ('ActiveProcessLimit', wintypes.DWORD), ('Affinity', ctypes.c_size_t),
                ('PriorityClass', wintypes.DWORD), ('SchedulingClass', wintypes.DWORD)]


class EXTENDED_LIMIT(ctypes.Structure):
    _fields_ = [('BasicLimitInformation', BASIC_LIMIT), ('IoInfo', IO_COUNTERS),
                ('ProcessMemoryLimit', ctypes.c_size_t), ('JobMemoryLimit', ctypes.c_size_t),
                ('PeakProcessMemoryUsed', ctypes.c_size_t), ('PeakJobMemoryUsed', ctypes.c_size_t)]


class ACCOUNTING(ctypes.Structure):
    _fields_ = [(name, ctypes.c_longlong) for name in (
        'TotalUserTime', 'TotalKernelTime', 'ThisPeriodTotalUserTime', 'ThisPeriodTotalKernelTime')]
    _fields_ += [(name, wintypes.DWORD) for name in (
        'TotalPageFaultCount', 'TotalProcesses', 'ActiveProcesses', 'TotalTerminatedProcesses')]


def run(command, output):
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                                 wintypes.DWORD, ctypes.c_void_p]
    kernel.QueryInformationJobObject.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    resume = ctypes.WinDLL('ntdll').NtResumeProcess
    resume.argtypes = [wintypes.HANDLE]
    resume.restype = ctypes.c_long
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    output.mkdir(parents=True, exist_ok=False)
    start = time.perf_counter()
    try:
        with (output / 'console.log').open('wb') as log:
            with subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT,
                                  creationflags=CREATE_SUSPENDED) as process:
                if not kernel.AssignProcessToJobObject(job, int(process._handle)):
                    process.kill()
                    raise ctypes.WinError(ctypes.get_last_error())
                status = resume(int(process._handle))
                if status != 0:
                    process.kill()
                    raise OSError('NtResumeProcess failed: ' + str(status))
                code = process.wait()
        elapsed = time.perf_counter() - start
        accounting, limits = ACCOUNTING(), EXTENDED_LIMIT()
        for kind, value in ((1, accounting), (9, limits)):
            if not kernel.QueryInformationJobObject(job, kind, ctypes.byref(value),
                                                     ctypes.sizeof(value), None):
                raise ctypes.WinError(ctypes.get_last_error())
        result = dict(command=command, exit_code=code, elapsed_seconds=elapsed,
                      cpu_user_seconds=accounting.TotalUserTime / 10_000_000,
                      cpu_kernel_seconds=accounting.TotalKernelTime / 10_000_000,
                      peak_job_commit_bytes=limits.PeakJobMemoryUsed,
                      peak_process_commit_bytes=limits.PeakProcessMemoryUsed,
                      total_processes=accounting.TotalProcesses,
                      active_processes_at_exit=accounting.ActiveProcesses,
                      measurement='Windows job accounting; peak memory is commit, not RSS')
        (output / 'resources.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
        print(json.dumps(result), flush=True)
        return code
    finally:
        kernel.CloseHandle(job)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('command', nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ['--'] else args.command
    if not command:
        parser.error('a benchmark command is required')
    return run(command, args.output)


if __name__ == '__main__':
    raise SystemExit(main())
