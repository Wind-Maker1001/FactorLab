"""Embed source commit identity in built distributions."""
import json
from pathlib import Path
import re
import shutil
import subprocess

from setuptools import setup
from setuptools.command.build_py import build_py
from setuptools.command.sdist import sdist


ROOT = Path(__file__).resolve().parent
PROVENANCE = Path('factorlab/resources/research-build.json')
COLAB_TOOLS = ('tools/research/colab_job.py', 'tools/research/colab_resources.py')


def source_provenance():
    if (ROOT / '.git').exists():
        changes = subprocess.check_output(
            ['git', '-C', str(ROOT), 'status', '--porcelain', '--untracked-files=all',
             '--', 'src', 'pyproject.toml', 'setup.py', 'MANIFEST.in', 'README.md',
             'LICENSE', 'NOTICE', *COLAB_TOOLS], text=True)
        if changes:
            raise ValueError('Build inputs differ from the Git commit; commit them before building')
        commit = subprocess.check_output(
            ['git', '-C', str(ROOT), 'rev-parse', '--verify', 'HEAD'], text=True).strip()
    else:
        commit = json.loads((ROOT / 'src' / PROVENANCE).read_text(encoding='utf-8'))['commit']
    if not re.fullmatch('[a-f0-9]{40}', commit):
        raise ValueError('A full Git commit is required for build provenance')
    return {'commit': commit}


def write_provenance(directory, provenance):
    destination = Path(directory) / PROVENANCE
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Setuptools may hard-link release-tree files to their source counterparts.
    destination.unlink(missing_ok=True)
    destination.write_text(json.dumps(provenance) + '\n', encoding='utf-8')


class BuildPy(build_py):
    def run(self):
        provenance = source_provenance()
        super().run()
        write_provenance(self.build_lib, provenance)
        for relative in COLAB_TOOLS:
            source = ROOT / relative
            destination = Path(self.build_lib) / 'factorlab/resources' / source.name
            destination.unlink(missing_ok=True)
            shutil.copyfile(source, destination)


class SourceDistribution(sdist):
    def make_release_tree(self, base_dir, files):
        provenance = source_provenance()
        super().make_release_tree(base_dir, files)
        write_provenance(Path(base_dir) / 'src', provenance)


if __name__ == '__main__':
    setup(cmdclass={'build_py': BuildPy, 'sdist': SourceDistribution})
