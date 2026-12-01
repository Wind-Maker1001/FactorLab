"""Measure fresh CI environments with empty and populated installer caches."""
import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import venv

from environment import ROOT, PROFILES, describe, install_command
from integration_checks import SUITES


TESTS = {
    'full': ['tests/research/test_signal_lock_native.py'],
    'locking': ['tests/research/test_signal_lock_native.py'],
    'fast': list(dict.fromkeys(target for suite in (
        'core', 'cross-market', 'financial-gates', 'configuration', 'locking')
        for target in SUITES[suite])),
    'current': ['tests/integrations/test_alpaca_execution.py',
                'tests/integrations/test_binance_futures_trading.py',
                'tests/integrations/test_disaster_recovery.py', 'tests/security'],
}


def disk_bytes(directory):
    return sum(path.stat().st_size for path in directory.rglob('*') if path.is_file())


def timed(command, log, cwd, env):
    started = time.perf_counter()
    with log.open('w', encoding='utf-8') as stream:
        result = subprocess.run([str(part) for part in command], cwd=cwd, env=env,
                                stdout=stream, stderr=subprocess.STDOUT)
    return dict(seconds=time.perf_counter() - started, exit_code=result.returncode,
                command=[str(part) for part in command], log=log.name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--uv', type=Path, required=True)
    parser.add_argument('--profiles', nargs='+', choices=PROFILES,
                        default=['full', 'fast', 'current', 'locking', 'package'])
    parser.add_argument('--installers', nargs='+', choices=('pip', 'uv'), default=['pip', 'uv'])
    parser.add_argument('--measure-cache-archive', action='store_true',
                        help='Measure local gzip archive save/restore cost; excludes network transfer')
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    uv = args.uv.resolve()
    report = dict(schema='FACTORLAB_CI_ENVIRONMENT_BENCHMARK_V1',
                  subject_sha=subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
                  platform=platform.platform(), machine=platform.machine(), python=sys.version,
                  runner=os.environ.get('RUNNER_NAME'), run_id=os.environ.get('GITHUB_RUN_ID'),
                  uv=subprocess.check_output([str(uv), '--version'], text=True).strip(),
                  pip=subprocess.check_output([sys.executable, '-m', 'pip', '--version'], text=True).strip(),
                  cache_restore_included=False, results=[])
    failed = False
    for profile in args.profiles:
        for installer in args.installers:
            cache = output / f'cache-{profile}-{installer}'
            cache.mkdir()
            env = dict(os.environ, PIP_CACHE_DIR=str(cache), UV_CACHE_DIR=str(cache),
                       PIP_DISABLE_PIP_VERSION_CHECK='1', UV_PYTHON_DOWNLOADS='never',
                       PYTHONUTF8='1', MPLBACKEND='Agg')
            env.pop('PYTHONPATH', None)
            for warmth in ('cold', 'hot'):
                label = f'{profile}-{installer}-{warmth}'
                environment = output / label
                started = time.perf_counter()
                venv.EnvBuilder(with_pip=True).create(environment)
                creation = time.perf_counter() - started
                binary = environment / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
                cache_before = disk_bytes(cache)
                install = timed(install_command(ROOT, profile, binary, installer, uv),
                                output / f'{label}-install.log', ROOT, env)
                check = None
                validation = None
                distributions = None
                if install['exit_code'] == 0:
                    check = timed([binary, '-m', 'pip', 'check'], output / f'{label}-check.log', ROOT, env)
                    distributions = json.loads(subprocess.check_output([
                        str(binary), '-I', '-c',
                        'import importlib.metadata,json; print(json.dumps(sorted('
                        '[(d.metadata["Name"],d.version) for d in importlib.metadata.distributions()])))'],
                        text=True, env=env))
                    if warmth == 'hot' and profile in TESTS:
                        with tempfile.TemporaryDirectory(prefix='ci05-pytest-', dir=ROOT) as temporary:
                            validation = timed([binary, '-m', 'pytest', *TESTS[profile], '-q', '-ra',
                                                '--basetemp', str(Path(temporary) / 'tests'),
                                                '-o', f'cache_dir={output / (label + "-pytest-cache")}',
                                                f'--junitxml={output / (label + "-tests.xml")}'],
                                               output / f'{label}-tests.log', ROOT, env)
                success = install['exit_code'] == 0 and check is not None and check['exit_code'] == 0
                success = success and (validation is None or validation['exit_code'] == 0)
                result = dict(profile=profile, installer=installer, cache=warmth,
                              definition=describe(ROOT, profile, installer), venv_seconds=creation,
                              install=install, check=check, validation=validation,
                              prepare_seconds=creation + install['seconds'] + (check['seconds'] if check else 0),
                              cache_bytes_before=cache_before, cache_bytes_after=disk_bytes(cache),
                              environment_bytes=disk_bytes(environment), distributions=distributions,
                              status='PASS' if success else 'FAIL')
                report['results'].append(result)
                failed |= not success
                (output / 'benchmark.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
                print(json.dumps({key: result[key] for key in (
                    'profile', 'installer', 'cache', 'prepare_seconds', 'environment_bytes', 'status')}), flush=True)
                shutil.rmtree(environment)
            if args.measure_cache_archive:
                archive = output / f'{profile}-{installer}-cache.tar.gz'
                restored = output / f'restored-{profile}-{installer}'
                restored.mkdir()
                started = time.perf_counter()
                with tarfile.open(archive, 'w:gz', compresslevel=1, dereference=True) as bundle:
                    bundle.add(cache, arcname='cache')
                save_seconds = time.perf_counter() - started
                started = time.perf_counter()
                with tarfile.open(archive) as bundle:
                    bundle.extractall(restored, filter='data')
                restore_seconds = time.perf_counter() - started
                report.setdefault('cache_archives', []).append(dict(
                    profile=profile, installer=installer, format='tar.gz-level1',
                    bytes=archive.stat().st_size, save_seconds=save_seconds,
                    restore_seconds=restore_seconds, network_transfer_included=False))
                (output / 'benchmark.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
                shutil.rmtree(restored)
                archive.unlink()
            shutil.rmtree(cache)
    return int(failed)


if __name__ == '__main__':
    raise SystemExit(main())
