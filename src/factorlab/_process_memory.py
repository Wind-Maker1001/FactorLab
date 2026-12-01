"""Process memory counters for bounded execution and data workloads."""
import ctypes
import os


if os.name == 'nt':
    class _Counters(ctypes.Structure):
        _fields_ = [('cb', ctypes.c_ulong), ('faults', ctypes.c_ulong)] + [
            (n, ctypes.c_size_t) for n in ('peak_rss', 'rss', 'peak_pool', 'pool',
                'peak_nonpage', 'nonpage', 'pagefile', 'peak_pagefile')]

    _kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    _psapi = ctypes.WinDLL('psapi', use_last_error=True)
    _kernel.GetCurrentProcess.restype = ctypes.c_void_p
    _psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Counters), ctypes.c_ulong]


def peak_memory_bytes():
    """OS process lifetime peak; not an estimate of whole-machine memory."""
    if os.name == 'nt':
        counters = _Counters()
        counters.cb = ctypes.sizeof(counters)
        if not _psapi.GetProcessMemoryInfo(_kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
            raise ctypes.WinError()
        return counters.peak_rss
    if os.name == 'posix':
        import resource
        import sys
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform == 'darwin' else 1024)
    return None
