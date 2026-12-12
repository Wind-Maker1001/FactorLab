"""Compare installed environments from an empty working directory."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from time import perf_counter


def probe(module):
    from importlib import import_module
    start = perf_counter()
    import_module(module)
    elapsed = perf_counter() - start
    imported = sorted({name.split('.')[0] for name in sys.modules} - sys.stdlib_module_names)
    if sys.platform == 'win32':
        import ctypes as c
        data = (c.c_size_t * 12)()
        if not c.windll.psapi.GetProcessMemoryInfo(c.c_void_p(-1), c.byref(data), c.sizeof(data)):
            raise c.WinError()
        peak = data[1]
    else:
        import resource
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
    print(json.dumps({'module': module, 'import_s': elapsed, 'imports': imported,
                      'probe_peak_bytes': peak, 'python': sys.version}))


if __name__ == '__main__':
    if sys.argv[1] == '--probe':
        probe(sys.argv[2])
    else:
        script = Path(__file__).resolve()
        with tempfile.TemporaryDirectory() as directory:
            from importlib.metadata import distributions
            packages = {dist.name: dist.version for dist in distributions()}
            for module in sys.argv[1:]:
                samples = []
                for _ in range(5):
                    start = perf_counter()
                    raw = subprocess.check_output([sys.executable, '-I', script, '--probe', module], cwd=directory)
                    sample = json.loads(raw)
                    sample['process_s'] = perf_counter() - start
                    samples.append(sample)
                size = sum(path.stat().st_size for path in Path(sys.prefix).rglob('*') if path.is_file())
                print(json.dumps({'venv_bytes': size, 'samples': samples, 'packages': packages}))
