"""Source identity survives wheel and source distribution packaging."""
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tarfile
import zipfile

import pytest


ROOT = Path(__file__).resolve().parents[2]
COMMIT = '1234567890abcdef1234567890abcdef12345678'
RESOURCE = 'factorlab/resources/research-build.json'


@pytest.fixture
def source(tmp_path):
    root = tmp_path / 'source'
    resources = root / 'src/factorlab/resources'
    resources.mkdir(parents=True)
    (resources / 'research-build.json').write_text(json.dumps({'commit': COMMIT}))
    (root / 'src/factorlab/__init__.py').write_text('')
    (root / '.gitignore').write_text('*.egg-info/\n__pycache__/\nbuild/\ndist/\n')
    (root / 'setup.py').write_bytes((ROOT / 'setup.py').read_bytes())
    tools = root / 'tools/research'
    tools.mkdir(parents=True)
    for name in ('colab_job.py', 'colab_resources.py'):
        (tools / name).write_bytes((ROOT / 'tools/research' / name).read_bytes())
    (root / 'MANIFEST.in').write_text(
        'include tools/research/colab_job.py tools/research/colab_resources.py\n')
    (root / 'pyproject.toml').write_text('''[build-system]
requires = ["setuptools", "wheel"]
build-backend = "setuptools.build_meta"
[project]
name = "factorlab-provenance-test"
version = "0.0.0"
[tool.setuptools.packages.find]
where = ["src"]
[tool.setuptools.package-data]
factorlab = ["resources/*.json"]
''')
    return root


def package(root, *commands):
    subprocess.run([sys.executable, '-m', 'build', '--no-isolation', *commands], cwd=root,
                   check=True, capture_output=True, text=True)


def git(root, *args):
    return subprocess.check_output(['git', '-C', str(root), *args], text=True).strip()


@pytest.fixture
def checkout(source):
    git(source, 'init')
    git(source, 'add', '.')
    git(source, '-c', 'user.name=Packaging Test', '-c', 'user.email=packaging@example.invalid',
        '-c', 'commit.gpgsign=false', 'commit', '-m', 'Packaging fixture')
    return source


def wheel_commit(root):
    with zipfile.ZipFile(next((root / 'dist').glob('*.whl'))) as wheel:
        return json.loads(wheel.read(RESOURCE))['commit']


def test_archive_wheel_preserves_independent_commit(source):
    package(source, '--wheel')
    assert wheel_commit(source) == COMMIT


def test_packaged_commit_admission_accepts_identity_and_rejects_mismatch(source, tmp_path):
    for relative in ('_filesystem.py', 'experiments/research_batch.py',
                     'experiments/research_tasks.py', 'experiments/research_contracts.py',
                     'experiments/research_process.py'):
        destination = source / 'src/factorlab' / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes((ROOT / 'src/factorlab' / relative).read_bytes())
    (source / 'src/factorlab/experiments/__init__.py').write_text('')
    package(source, '--wheel')
    installed = tmp_path / 'installed'
    with zipfile.ZipFile(next((source / 'dist').glob('*.whl'))) as wheel:
        wheel.extractall(installed)
    subprocess.run([sys.executable, '-I', '-c', '''
import sys
sys.path.insert(0, sys.argv[1])
from factorlab.experiments.research_batch import installed_commit
assert installed_commit(sys.argv[2])['commit'] == sys.argv[2]
try:
    installed_commit('0' * 40)
except ValueError as error:
    assert 'differs from submitted research commit' in str(error)
else:
    raise AssertionError('Mismatched commit was admitted')
''', str(installed), COMMIT], check=True, cwd=tmp_path, capture_output=True, text=True)


def test_sdist_to_wheel_preserves_independent_commit(source, tmp_path):
    package(source, '--sdist')
    with tarfile.open(next((source / 'dist').glob('*.tar.gz'))) as archive:
        archive.extractall(tmp_path / 'unpacked', filter='data')
    unpacked = next((tmp_path / 'unpacked').iterdir())
    assert json.loads((unpacked / 'src' / RESOURCE).read_text())['commit'] == COMMIT
    package(unpacked, '--wheel')
    assert wheel_commit(unpacked) == COMMIT


def test_unidentified_source_is_rejected(source):
    (source / 'src' / RESOURCE).unlink()
    with pytest.raises(FileNotFoundError):
        runpy.run_path(str(source / 'setup.py'))['source_provenance']()


def test_invalid_archive_identity_is_rejected(source):
    (source / 'src' / RESOURCE).write_text(json.dumps({'commit': 'submitted-label'}))
    with pytest.raises(ValueError, match='full Git commit'):
        runpy.run_path(str(source / 'setup.py'))['source_provenance']()


def test_checkout_wheel_identity_comes_from_git_not_resource(checkout):
    expected = git(checkout, 'rev-parse', '--verify', 'HEAD')
    package(checkout, '--wheel')
    assert wheel_commit(checkout) == expected
    assert json.loads((checkout / 'src' / RESOURCE).read_text())['commit'] == COMMIT


def assert_colab_resources(root):
    with zipfile.ZipFile(next((root / 'dist').glob('*.whl'))) as wheel:
        for name in ('colab_job.py', 'colab_resources.py'):
            assert wheel.read('factorlab/resources/' + name) == (
                ROOT / 'tools/research' / name).read_bytes()


@pytest.mark.parametrize('preinjected', [False, True])
def test_direct_wheel_contains_colab_sibling_resources(source, tmp_path, preinjected):
    if preinjected:
        for name in ('colab_job.py', 'colab_resources.py'):
            (source / 'src/factorlab/resources' / name).write_bytes(
                (source / 'tools/research' / name).read_bytes())
    package(source, '--wheel')
    assert_colab_resources(source)
    installed = tmp_path / 'installed'
    with zipfile.ZipFile(next((source / 'dist').glob('*.whl'))) as wheel:
        wheel.extractall(installed)
    controller = installed / 'factorlab/resources/colab_job.py'
    result = subprocess.run([sys.executable, str(controller), '--help'], cwd=tmp_path,
                            check=True, capture_output=True, text=True)
    assert 'usage:' in result.stdout.lower()
    subprocess.run([sys.executable, '-I', '-c',
                    'import sys; sys.path.insert(0, sys.argv[1]); '
                    'import colab_resources; assert callable(colab_resources.Resources)',
                    str(controller.parent)], cwd=tmp_path, check=True, capture_output=True, text=True)


def test_checkout_sdist_to_wheel_identity(checkout):
    expected = git(checkout, 'rev-parse', '--verify', 'HEAD')
    package(checkout)
    assert_colab_resources(checkout)
    assert wheel_commit(checkout) == expected
    assert json.loads((checkout / 'src' / RESOURCE).read_text())['commit'] == COMMIT


@pytest.mark.parametrize('path', ['src/factorlab/__init__.py', 'pyproject.toml',
                                 'src/factorlab/new_module.py',
                                 'tools/research/colab_job.py',
                                 'tools/research/colab_resources.py'])
def test_dirty_build_inputs_are_rejected(checkout, path):
    changed = checkout / path
    changed.write_text(changed.read_text() + '\n# modified\n' if changed.exists() else '# new\n')
    with pytest.raises(ValueError, match='Build inputs differ'):
        runpy.run_path(str(checkout / 'setup.py'))['source_provenance']()


@pytest.mark.parametrize('change', ['modified', 'deleted', 'staged', 'staged_deleted', 'untracked'])
def test_dirty_sdist_only_input_is_rejected(checkout, change):
    config = checkout / 'configs/study.json'
    config.parent.mkdir()
    config.write_text('{}')
    with (checkout / 'MANIFEST.in').open('a') as stream:
        stream.write('recursive-include configs *.json\n')
    git(checkout, 'add', '.')
    git(checkout, '-c', 'user.name=Packaging Test', '-c', 'user.email=packaging@example.invalid',
        '-c', 'commit.gpgsign=false', 'commit', '-m', 'Include source-only configuration')
    if change in ('deleted', 'staged_deleted'):
        config.unlink()
        if change == 'staged_deleted':
            git(checkout, 'add', str(config))
    elif change == 'untracked':
        (config.parent / 'new.json').write_text('{}')
    else:
        config.write_text('{"changed": true}')
        if change == 'staged':
            git(checkout, 'add', str(config))
    with pytest.raises(subprocess.CalledProcessError) as failure:
        package(checkout, '--sdist')
    assert 'Source distribution inputs differ' in failure.value.stderr


def test_excluded_dirty_documentation_allows_sdist(checkout):
    docs = checkout / 'docs'
    docs.mkdir()
    note = docs / 'excluded.md'
    note.write_text('Original')
    git(checkout, 'add', '.')
    git(checkout, '-c', 'user.name=Packaging Test', '-c', 'user.email=packaging@example.invalid',
        '-c', 'commit.gpgsign=false', 'commit', '-m', 'Excluded documentation fixture')
    note.write_text('Changed')
    package(checkout, '--sdist')


def test_unrelated_documentation_does_not_change_build_admission(checkout):
    (checkout / 'docs').mkdir()
    (checkout / 'docs/notes.md').write_text('Unrelated working notes')
    assert runpy.run_path(str(checkout / 'setup.py'))['source_provenance']() == {
        'commit': git(checkout, 'rev-parse', '--verify', 'HEAD')}
