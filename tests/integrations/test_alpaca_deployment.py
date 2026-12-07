from argparse import Namespace
from pathlib import Path
import runpy
import subprocess
import io
import tarfile

import pytest


def test_binance_release_command_is_isolated_and_acceptance_checks_identity(tmp_path, monkeypatch):
    from tools import install_demo_strategy_runtime as installer

    release = tmp_path / 'release-b'
    python = str(release / 'venv/bin/python')
    command = installer.runtime_command(python)
    assert command[:3] == [python, '-I', '-m']
    installer.require_release_source(release / 'source/src', release)
    installer.require_release_source(release / 'venv/lib/python3.13/site-packages', release)
    with pytest.raises(ValueError, match='outside the requested release'):
        installer.require_release_source(tmp_path / 'release-a/source/src', release)
    monkeypatch.setenv('PYTHONPATH', str(tmp_path / 'release-a/source/src'))
    monkeypatch.setattr(Path, 'read_bytes', lambda _: ('\0'.join(command) + '\0').encode())
    installer.require_runtime_command(123, command)
    for wrong in ([python, *command[2:]], [str(tmp_path / 'release-a/venv/bin/python'), *command[1:]]):
        monkeypatch.setattr(Path, 'read_bytes', lambda _, wrong=wrong: ('\0'.join(wrong) + '\0').encode())
        with pytest.raises(RuntimeError, match='isolated release command'):
            installer.require_runtime_command(123, command)


@pytest.mark.parametrize('isolated', [False, True])
@pytest.mark.parametrize('running', [False, True])
@pytest.mark.parametrize('market', ['binance', 'alpaca'])
def test_previous_source_probe_matches_runtime_isolation(tmp_path, monkeypatch, isolated, running, market):
    import ast
    import os
    import shlex
    import sys

    root = Path(__file__).parents[2]
    old = tmp_path / 'release-a/src'
    old.mkdir(parents=True)
    environment = {'PYTHONPATH': str(old)}
    argv = ['/release-b/venv/bin/python', *(['-I'] if isolated else []), '-m', 'runtime']
    original_path = list(sys.path)
    monkeypatch.setattr(sys, 'path', original_path.copy())
    if market == 'binance':
        tree = ast.parse((root / 'tools/install_demo_strategy_runtime.py').read_text())
        assignment = next(node for node in ast.walk(tree) if isinstance(node, ast.Assign)
                          and any(isinstance(target, ast.Name) and target.id == 'old_source'
                                  for target in node.targets))
        code = eval(compile(ast.Expression(assignment.value.args[-1]), '<probe>', 'eval'),
                    dict(environment=environment, old_command=argv, os=os))
    else:
        text = (root / 'tools/install_alpaca_paper_runtime.sh').read_text()
        code = text.split("-I -B -c 'import os,shlex,sys\n", 1)[1].split("' \"$previous_pid\"", 1)[0]
        code = 'import os,shlex,sys\n' + code
        launcher = tmp_path / 'run'
        launcher.write_text('#!/bin/sh\nexec ' + shlex.join(argv) + '\n')
        execution = '{ path=' + launcher.as_posix() + ' ; argv[]=' + launcher.as_posix() + ' ; ignore_errors=no ; }'
        monkeypatch.setattr(sys, 'argv', ['probe', '123' if running else '0', execution])
        monkeypatch.setattr(sys, 'stdin', io.StringIO('PYTHONPATH=' + shlex.quote(str(old))))
        monkeypatch.setattr(Path, 'read_bytes', lambda _: ('\0'.join(argv) + '\0').encode())
        read_text = Path.read_text
        monkeypatch.setattr(Path, 'read_text', lambda path, *a, **kw:
                            'PYTHONPATH=' + str(old) + '\0' if str(path).endswith('environ')
                            else read_text(path, *a, **kw))
    exec(code, {})
    assert (str(old) in sys.path) is (not isolated)
    if isolated:
        assert sys.path == original_path


def test_alpaca_retained_instances_override_tracks_current_launcher(tmp_path):
    import shlex
    import shutil
    shell = shutil.which('bash')
    assert shell is not None
    root = Path(__file__).parents[2]
    installer = (root / 'tools/install_alpaca_paper_runtime.sh').read_text()
    launcher_line = next(line for line in installer.splitlines() if line.startswith("printf '#!/bin/sh"))
    override_block = installer.split('instances_override=', 1)[1].split('systemctl daemon-reload', 1)[0]
    # Execute only generated-file commands in a temporary tree, never deployment commands.
    override = tmp_path / '96-p11-01-instances.conf'
    for revision, migration in [('a' * 40, 'p11-review-fixes'), ('b' * 40, 'default')]:
        release = tmp_path / revision
        release.mkdir()
        override.write_text('stale revision-a' if migration == 'default' else '')
        script = '\n'.join([
            'release=' + shlex.quote(release.as_posix()),
            'base=' + shlex.quote(tmp_path.as_posix()),
            'revision=' + revision, 'migration=' + migration, 'state_root=/state',
            launcher_line,
            'instances_override=' + shlex.quote(override.as_posix()), override_block.split('\n', 1)[1],
        ])
        subprocess.run([shell, '-c', script], check=True, capture_output=True, text=True)
        assert override.read_text() == ('[Service]\nExecStart=\nExecStart=' + tmp_path.as_posix()
                                        + '/current/run --instances /state/p11-01/instances.json\n')
        launcher = (release / 'run').read_text()
        assert f'--revision {revision} "$@"' in launcher
        assert '/venv/bin/python -I -m ' in launcher
        assert revision not in override.read_text()


def test_release_archive_preserves_linux_installer_line_endings(tmp_path):
    root = Path(__file__).parents[2]
    subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True)
    (tmp_path / '.gitattributes').write_bytes((root / '.gitattributes').read_bytes())
    (tmp_path / 'install.sh').write_bytes(b'#!/bin/sh\r\nset -eu\r\n')
    git = ['git', '-C', str(tmp_path), '-c', 'core.autocrlf=true']
    subprocess.run(git + ['add', '.'], check=True, capture_output=True)
    subprocess.run(git + ['-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
                         'commit', '-qm', 'fixture'], check=True, capture_output=True)
    archive = subprocess.check_output(git + ['archive', 'HEAD'])
    with tarfile.open(fileobj=io.BytesIO(archive)) as bundle:
        assert bundle.extractfile('install.sh').read() == b'#!/bin/sh\nset -eu\n'


@pytest.mark.parametrize('review_fixes', [False, True])
def test_deploy_uses_committed_installer_not_working_tree(tmp_path, monkeypatch, review_fixes):
    deploy = runpy.run_path(str(Path(__file__).parents[2] / 'tools/deploy_alpaca_paper_runtime.py'))['deploy']
    revision = 'a' * 40
    commands = []
    monkeypatch.setattr(subprocess, 'check_output', lambda *_, **__: revision + '\n')
    monkeypatch.setattr(subprocess, 'run', lambda command, **kwargs: commands.append(command))
    deploy(Namespace(repo=str(tmp_path), commit=revision, key='key', user='azureuser',
                     host='example.invalid', credential_file=None, p11_review_fixes=review_fixes))
    scp = next(command for command in commands if command[0] == 'scp')
    assert len(scp) == 6
    assert all('install_alpaca_paper_runtime.sh' not in part for part in scp)
    install = next(command[-1] for command in commands if command[0] == 'ssh' and 'sudo sh' in command[-1])
    remote = scp[-1].split(':', 1)[1].rstrip('/')
    assert remote.startswith(f'/tmp/factorlab-alpaca-{revision}-')
    assert f'tar -xf {remote}/release.tar' in install
    assert f'sudo sh {remote}/tools/install_alpaca_paper_runtime.sh' in install
    assert install.endswith(' p11-review-fixes' if review_fixes else ' default')
    commands.clear()
    deploy(Namespace(repo=str(tmp_path), commit=revision, key='key', user='azureuser',
                     host='example.invalid', credential_file=None, p11_review_fixes=review_fixes))
    second = next(command for command in commands if command[0] == 'scp')
    assert second[-1] != scp[-1]
