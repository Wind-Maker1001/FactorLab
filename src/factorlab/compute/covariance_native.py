"""Optional strict-floating-point rolling covariance compiler adapter."""
import ctypes
from functools import lru_cache
from hashlib import sha256
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import warnings

import numpy as np


@lru_cache(maxsize=1)
def library():
    """Load the optional kernel; missing compiler selects the centered reference."""
    try:
        compiler = version('ziglang')
    except PackageNotFoundError:
        warnings.warn('Rolling covariance uses the O(N*M*W) centered reference; '
                      'install factorlab[monte-carlo-native] for O(N*M) research workloads.',
                      RuntimeWarning, stacklevel=2)
        return None
    source = Path(__file__).with_name('covariance_kernel.cpp')
    key = sha256(source.read_bytes() + (platform.system() + platform.machine() + compiler).encode()).hexdigest()[:24]
    root = Path(tempfile.gettempdir()) / 'factorlab-covariance-native' / key
    root.mkdir(parents=True, exist_ok=True)
    target = root / ('covariance.dll' if sys.platform == 'win32' else 'covariance.so')
    if not target.exists():
        with tempfile.TemporaryDirectory(dir=root) as temporary:
            output = Path(temporary) / target.name
            subprocess.run([sys.executable, '-m', 'ziglang', 'c++', str(source),
                            '-std=c++17', '-O3', '-ffp-contract=off', '-fno-fast-math',
                            '-shared', '-o', str(output),
                            *(['-mlong-double-80'] if sys.platform == 'win32' and
                              platform.machine().lower() in ('amd64', 'x86_64') else []),
                            *([] if sys.platform == 'win32' else ['-fPIC'])], check=True)
            try:
                target.hardlink_to(output)
            except FileExistsError:
                # Concurrent workers publish the same immutable cache entry.
                pass
    loaded = ctypes.CDLL(str(target))
    doubles = np.ctypeslib.ndpointer(dtype=np.float64, flags='C_CONTIGUOUS')
    loaded.rolling_covariance.argtypes = [doubles, doubles, ctypes.c_int64,
                                        ctypes.c_int64, ctypes.c_int64, doubles]
    loaded.rolling_covariance.restype = None
    return loaded
