"""Resolve requirements-based CI environments and install into an explicit interpreter."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
PROFILES = {
    name: (f'requirements/ci-{name}.txt',)
    for name in ('fast', 'current', 'locking', 'grid', 'package', 'package-smoke',
                 'runtime-binance', 'runtime-alpaca', 'runtime-cloud', 'runtime-dr')
}
PROFILES['targeted'] = PROFILES['current']
PROFILES['current-parallel'] = (*PROFILES['current'], 'requirements/ci-parallel-test.txt')
PROFILES['full'] = tuple('requirements/' + name + '.txt' for name in (
    'py314-core', 'dev', 'suppliers', 'cross-market', 'scalable-compute'))


def requirement_inputs(repository, requirements):
    """Include transitive -r/-c inputs, independent of absolute checkout location."""
    pending = [repository / name for name in requirements]
    inputs = {}
    while pending:
        path = pending.pop().resolve()
        relative = path.relative_to(repository.resolve()).as_posix()
        if relative in inputs:
            continue
        contents = path.read_bytes()
        inputs[relative] = hashlib.sha256(contents).hexdigest()
        for line in contents.decode('utf-8').splitlines():
            line = line.strip()
            for prefix in ('-r ', '--requirement ', '--requirement=',
                           '-c ', '--constraint ', '--constraint='):
                if line.startswith(prefix):
                    pending.append(path.parent / line[len(prefix):].strip())
                    break
    return dict(sorted(inputs.items()))


def describe(repository, profile, installer, python_version=None, system=None, machine=None):
    requirements = PROFILES[profile]
    inputs = requirement_inputs(repository, requirements)
    digest = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
    version = python_version or f'{sys.version_info.major}.{sys.version_info.minor}'
    system = system or platform.system()
    machine = machine or platform.machine()
    # Cache contents are downloaded distributions, never environments or test results.
    key = f'factorlab-download-v1-{system}-{machine}-{version}-{installer}-{digest}'
    return dict(profile=profile, requirements=list(requirements), inputs=inputs,
                cache_key=key, installer=installer, python=version)


def install_command(repository, profile, python, installer='pip', uv='uv'):
    command = ([str(python), '-m', 'pip', 'install', '--disable-pip-version-check']
               if installer == 'pip' else [str(uv), 'pip', 'install', '--python', str(python)])
    return command + [part for name in PROFILES[profile]
                      for part in ('-r', str(repository / name))]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repository', type=Path, default=ROOT)
    parser.add_argument('--profile', choices=PROFILES, required=True)
    parser.add_argument('--installer', choices=('pip', 'uv'), default='pip')
    parser.add_argument('--uv', default='uv')
    parser.add_argument('--python', type=Path, default=Path(sys.executable))
    parser.add_argument('--install', action='store_true')
    parser.add_argument('--github-output', type=Path)
    args = parser.parse_args()
    repository = args.repository.resolve()
    target = json.loads(subprocess.check_output([
        str(args.python), '-I', '-c',
        'import json,platform,sys; print(json.dumps([f"{sys.version_info.major}.{sys.version_info.minor}",'
        'platform.system(),platform.machine()]))'], text=True))
    description = describe(repository, args.profile, args.installer, *target)
    cache_variable = 'PIP_CACHE_DIR' if args.installer == 'pip' else 'UV_CACHE_DIR'
    cache_path = os.environ.get(cache_variable)
    if cache_path is None:
        command = ([str(args.python), '-m', 'pip', 'cache', 'dir'] if args.installer == 'pip'
                   else [args.uv, 'cache', 'dir'])
        cache_path = subprocess.check_output(command, text=True).strip()
    description['cache_path'] = cache_path
    if args.github_output:
        with args.github_output.open('a', encoding='utf-8') as stream:
            stream.write(f"cache-key={description['cache_key']}\ncache-path={cache_path}\n")
    print(json.dumps(description, indent=2), flush=True)
    if args.install:
        subprocess.run(install_command(repository, args.profile, args.python, args.installer, args.uv),
                       cwd=repository, check=True)


if __name__ == '__main__':
    main()
