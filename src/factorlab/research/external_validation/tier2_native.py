"""Strict-floating-point native Tier-2 accounts, built with the Grid toolchain."""
import ctypes
from functools import lru_cache
from hashlib import sha256
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
import platform
import subprocess
import sys
import tempfile

import numpy as np


@lru_cache(maxsize=1)
def library():
    source = Path(__file__).with_name('tier2_kernel.cpp')
    compiler = version('ziglang')
    key = sha256(source.read_bytes() + (platform.system() + platform.machine() + compiler).encode()).hexdigest()[:24]
    root = Path(tempfile.gettempdir()) / 'factorlab-tier2-native' / key
    root.mkdir(parents=True, exist_ok=True)
    target = root / ('tier2.dll' if sys.platform == 'win32' else 'tier2.so')
    if not target.exists():
        with tempfile.TemporaryDirectory(dir=root) as temporary:
            output = Path(temporary) / target.name
            subprocess.run([sys.executable, '-m', 'ziglang', 'c++', str(source),
                            '-std=c++17', '-O3', '-ffp-contract=off', '-fno-fast-math',
                            '-shared', '-o', str(output),
                            *([] if sys.platform == 'win32' else ['-fPIC'])], check=True)
            try:
                target.hardlink_to(output)
            except FileExistsError:
                # Another spawned worker published the same immutable build.
                pass
    loaded = ctypes.CDLL(str(target))
    doubles = np.ctypeslib.ndpointer(dtype=np.float64, flags='C_CONTIGUOUS')
    loaded.tier2_accounts.argtypes = [doubles] * 5 + [ctypes.c_int] * 3 + [ctypes.c_double] * 4 + [doubles, doubles, ctypes.c_int]
    loaded.tier2_accounts.restype = None
    return loaded


@lru_cache(maxsize=1)
def resolve_accounts():
    from factorlab.compute.backend import BackendCapability, BackendStatus, Device, resolve_compute
    from factorlab.compute.config import ComputeConfig

    def native_probe(config):
        try:
            compiler = version('ziglang')
        except PackageNotFoundError:
            return BackendStatus(False, 'ziglang compiler is not installed')
        library()
        return BackendStatus(True, version=compiler, runtime_available=True)

    capabilities = (
        BackendCapability(Device.CPU, 'tier2-zig', native_probe),
        BackendCapability(Device.CPU, 'tier2-python',
                          lambda config: BackendStatus(True, runtime_available=True)),
    )
    return resolve_compute(capabilities, ComputeConfig(device='cpu'))


def simulate(close, opening, volume, sp, indicators, forecast, *, warmup_days,
             omit_sndk, fee_rate, slippage_bps, volume_cap_ratio, initial_capital,
             trace=None):
    asset = np.stack([indicators[key] for key in (
        'ma28', 'vol21', 'high', 'confirmed', 'score42', 'dd42', 'rel10')]
        + [forecast, indicators['down_jump'], indicators['semidev63']], axis=1)
    market = np.column_stack([indicators['qqq_ma63'], indicators['breadth'], sp,
        indicators['sp_fast63'], indicators['sp_slow126'], indicators['sp_long200'],
        indicators['sp_dd'], indicators['sp_trend'], indicators['breadth_diff10']])
    output = np.empty((3, 7))
    traces = np.empty((3, len(close)-warmup_days, 38)) if trace is not None else np.empty(1)
    library().tier2_accounts(*(np.ascontiguousarray(a, dtype=np.float64) for a in
        (close, opening, volume, asset, market)), len(close), warmup_days, int(omit_sndk),
        initial_capital, fee_rate, slippage_bps, volume_cap_ratio, output, traces, int(trace is not None))
    if trace is not None:
        trace.update(zip(('v69', 'v179', 'v182'), traces))
    names = ('terminal_nav', 'loss', 'net_return', 'max_dd', 'fees', 'fills', 'mean_exposure')
    return {version: {name: int(value) if name == 'fills' else float(value)
                      for name, value in zip(names, row)}
            for version, row in zip(('v69', 'v179', 'v182'), output)}
