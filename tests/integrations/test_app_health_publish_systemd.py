"""Synthetic, opt-in probes of the publisher's actual systemd mount namespace."""

from configparser import ConfigParser
import os
from pathlib import Path
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4


_PROBE = '''
import errno
import os
from pathlib import Path
import sys

fixed = sys.argv[1] == 'fixed'
capabilities = next(line for line in Path('/proc/self/status').read_text().splitlines()
                    if line.startswith('CapEff:'))
print(f'mode={sys.argv[1]} uid={os.getuid()} {capabilities}', flush=True)
for directory in (
    '/etc/factorlab-demo', '/etc/factorlab-alpaca', '/etc/factorlab-alpaca-paper',
    '/etc/factorlab-dr',
):
    assert Path(directory).is_dir(), directory
    secret = Path(directory) / 'synthetic-secret'
    if fixed or directory not in ('/etc/factorlab-alpaca-paper', '/etc/factorlab-dr'):
        try:
            secret.read_text()
        except OSError as error:
            assert error.errno in (errno.EACCES, errno.EPERM, errno.ENOENT), error
            print(f'secret denied: {directory} errno={error.errno}', flush=True)
        else:
            raise AssertionError(f'secret readable: {secret}')
    else:
        assert secret.read_text() == 'synthetic-secret'
        print(f'secret readable: {directory}', flush=True)
for name in ('cloud-health.json', 'health.json', 'tradfi-health.json'):
    health = Path('/run/factorlab-app-health-sources') / name
    assert health.read_text() == 'synthetic-health'
    try:
        health.write_text('changed')
    except OSError as error:
        assert error.errno in (errno.EROFS, errno.EACCES, errno.EPERM), error
    else:
        raise AssertionError(f'health writable: {health}')
    print(f'health readable/write denied: {health}', flush=True)
try:
    Path('/etc/write-probe').write_text('changed')
except OSError as error:
    assert error.errno in (errno.EROFS, errno.EACCES, errno.EPERM), error
else:
    raise AssertionError('root filesystem writable')
print('namespace probe passed', flush=True)
'''


def _exercise_namespace(tmp_path):
    systemd = Path(__file__).resolve().parents[2] / 'deploy' / 'systemd'
    unit = ConfigParser(interpolation=None)
    unit.optionxform = str
    unit.read(systemd / 'factorlab-app-health-publish.service', encoding='utf-8')
    root = tmp_path / 'root'
    for path in (
        'etc/factorlab-demo', 'etc/factorlab-alpaca', 'etc/factorlab-alpaca-paper',
        'etc/factorlab-dr',
    ):
        directory = root / path
        directory.mkdir(parents=True)
        (directory / 'synthetic-secret').write_text('synthetic-secret', encoding='utf-8')
    (root / 'var/lib').mkdir(parents=True)
    (root / 'run/factorlab-app-health-sources').mkdir(parents=True)
    sources = tmp_path / 'sources'
    sources.mkdir()
    binds = []
    for line in (systemd / 'app-health-source-paths.example.conf').read_text(encoding='utf-8').splitlines():
        if line.startswith('BindReadOnlyPaths='):
            _, destination = line.split('=', 1)[1].split(':', 1)
            source = sources / Path(destination).name
            source.write_text('synthetic-health', encoding='utf-8')
            binds.append(f'{source}:{destination}')
    excluded = {'EnvironmentFile', 'Environment', 'ExecStart'}
    for mode in ('baseline', 'fixed'):
        properties = []
        for key, value in unit['Service'].items():
            if key in excluded:
                continue
            if key == 'InaccessiblePaths':
                paths = value.split()
                if mode == 'baseline':
                    paths = [path for path in paths if path not in (
                        '-/etc/factorlab-alpaca-paper', '-/etc/factorlab-dr',
                    )]
                # Resolve exclusions inside the synthetic root, not the host's /etc.
                value = ' '.join('-+' + path.removeprefix('-') for path in paths)
            properties.append(f'--property={key}={value}')
        runtime_binds = [f'{path}:{path}' for path in ('/usr', '/lib', '/lib64') if Path(path).exists()]
        result = subprocess.run([
            'systemd-run', '--wait', '--pipe', '--collect',
            f'--unit=factorlab-health-namespace-{uuid4().hex}',
            f'--property=RootDirectory={root}', '--property=MountAPIVFS=yes',
            f'--property=BindReadOnlyPaths={" ".join([*runtime_binds, *binds])}',
            *properties, '--', '/usr/bin/python3', '-I', '-c', _PROBE, mode,
        ], capture_output=True, text=True, timeout=60)
        assert result.returncode == 0, f'{mode}: {shlex.join(result.args)}\n{result.stdout}\n{result.stderr}'
        assert 'namespace probe passed' in result.stdout
        print(result.stdout, end='', flush=True)


@unittest.skipUnless(
    sys.platform == 'linux' and os.environ.get('FACTORLAB_TEST_SYSTEMD_NAMESPACE') == '1',
    'requires opt-in Linux system systemd manager and root',
)
class PublisherNamespaceTest(unittest.TestCase):
    def test_secrets_denied_and_health_read_only(self):
        with TemporaryDirectory(prefix='factorlab-health-namespace-', dir='/var/tmp') as directory:
            _exercise_namespace(Path(directory))


if __name__ == '__main__':
    unittest.main()
