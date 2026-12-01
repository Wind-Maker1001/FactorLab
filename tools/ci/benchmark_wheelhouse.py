"""Measure wheelhouse creation, local transfer archive and fresh offline installation."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import time
import venv

from environment import ROOT, PROFILES


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--profile', choices=PROFILES, default='locking')
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    wheelhouse = output / 'wheelhouse'
    wheelhouse.mkdir()
    env = dict(os.environ, PIP_CACHE_DIR=str(output / 'cold-pip-cache'),
               PIP_DISABLE_PIP_VERSION_CHECK='1')
    requirements = [part for path in PROFILES[args.profile] for part in ('-r', str(ROOT / path))]
    started = time.perf_counter()
    with (output / 'produce.log').open('w', encoding='utf-8') as log:
        subprocess.run([sys.executable, '-m', 'pip', 'wheel', '--wheel-dir', str(wheelhouse),
                        *requirements], env=env, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=True)
    produce_seconds = time.perf_counter() - started
    archive = output / 'wheelhouse.tar'
    started = time.perf_counter()
    with tarfile.open(archive, 'w') as bundle:
        bundle.add(wheelhouse, arcname='wheelhouse')
    archive_seconds = time.perf_counter() - started
    restored = output / 'restored'
    restored.mkdir()
    started = time.perf_counter()
    with tarfile.open(archive) as bundle:
        bundle.extractall(restored, filter='data')
    restore_seconds = time.perf_counter() - started
    environment = output / 'environment'
    venv.EnvBuilder(with_pip=True).create(environment)
    binary = environment / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    started = time.perf_counter()
    with (output / 'install.log').open('w', encoding='utf-8') as log:
        subprocess.run([str(binary), '-m', 'pip', 'install', '--no-index', '--find-links',
                        str(restored / 'wheelhouse'), *requirements], env=env, cwd=ROOT,
                       stdout=log, stderr=subprocess.STDOUT, check=True)
        subprocess.run([str(binary), '-m', 'pip', 'check'], env=env, stdout=log,
                       stderr=subprocess.STDOUT, check=True)
    install_seconds = time.perf_counter() - started
    report = dict(profile=args.profile, python=sys.version, produce_seconds=produce_seconds,
                  archive_seconds=archive_seconds, restore_seconds=restore_seconds,
                  install_and_check_seconds=install_seconds, archive_bytes=archive.stat().st_size,
                  network_transfer_included=False,
                  wheelhouse_bytes=sum(path.stat().st_size for path in wheelhouse.iterdir()))
    (output / 'wheelhouse-benchmark.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report), flush=True)
    for path in (wheelhouse, restored, environment, output / 'cold-pip-cache'):
        shutil.rmtree(path)
    archive.unlink()


if __name__ == '__main__':
    main()
