"""Run one synthetic measurement under a Windows process commit budget."""
import ctypes
from ctypes import wintypes as W
import json
import runpy
import sys
import psutil

class Basic(ctypes.Structure):
    _fields_ = [('process_time', ctypes.c_int64), ('job_time', ctypes.c_int64),
                ('flags', W.DWORD), ('minimum_working_set', ctypes.c_size_t),
                ('maximum_working_set', ctypes.c_size_t), ('active_processes', W.DWORD),
                ('affinity', ctypes.c_size_t), ('priority', W.DWORD), ('scheduling', W.DWORD)]

class IO(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint64) for name in ('read_ops', 'write_ops', 'other_ops', 'read_bytes', 'write_bytes', 'other_bytes')]

class Extended(ctypes.Structure):
    _fields_ = [('basic', Basic), ('io', IO), ('process_memory', ctypes.c_size_t),
                ('job_memory', ctypes.c_size_t), ('peak_process_memory', ctypes.c_size_t),
                ('peak_job_memory', ctypes.c_size_t)]

kernel = ctypes.WinDLL('kernel32', use_last_error=True)
kernel.CreateJobObjectW.argtypes = (ctypes.c_void_p, W.LPCWSTR)
kernel.CreateJobObjectW.restype = W.HANDLE
kernel.SetInformationJobObject.argtypes = (W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD)
kernel.AssignProcessToJobObject.argtypes = (W.HANDLE, W.HANDLE)
kernel.GetCurrentProcess.restype = W.HANDLE
job = kernel.CreateJobObjectW(None, None)
if not job:
    raise ctypes.WinError(ctypes.get_last_error())
limits = Extended()
limits.basic.flags = 0x100  # JOB_OBJECT_LIMIT_PROCESS_MEMORY: private committed bytes.
limits.process_memory = 1024 ** 3
if not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
    raise ctypes.WinError(ctypes.get_last_error())
if not kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess()):
    raise ctypes.WinError(ctypes.get_last_error())
process = psutil.Process()
process.cpu_affinity(process.cpu_affinity()[:2])
print(json.dumps({'cpu_affinity':process.cpu_affinity(), 'process_commit_limit_bytes':limits.process_memory,
                  'limit_scope':'Windows Job process private commit; RSS measured separately; not an Azure VM'}), flush=True)
script = sys.argv[1]
sys.argv = sys.argv[1:]
runpy.run_path(script, run_name='__main__')
