from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import stat
import zipfile

import pytest


PATH = Path(__file__).parents[2] / 'deploy/azure/health_package.py'
spec = spec_from_file_location('health_package', PATH)
package = module_from_spec(spec)
spec.loader.exec_module(package)


def test_linux_runtime_can_read_files_and_traverse_directories(tmp_path):
    source = tmp_path / 'source.zip'
    destination = tmp_path / 'corrected.zip'
    with zipfile.ZipFile(source, 'w') as archive:
        archive.writestr('host.json', '{}')
        archive.writestr('function_app.py', 'import azure.functions')
        archive.writestr('.python_packages/', '')
        archive.writestr('.python_packages/module.py', 'value = 1')
    package.normalize_linux_permissions(source, destination)
    with zipfile.ZipFile(destination) as archive:
        for entry in archive.infolist():
            mode = entry.external_attr >> 16
            assert entry.create_system == 3
            if entry.is_dir():
                assert stat.S_ISDIR(mode)
                assert mode & 0o777 == 0o755
            else:
                assert stat.S_ISREG(mode)
                assert mode & 0o777 == 0o644
        assert archive.read('function_app.py') == b'import azure.functions'
    with pytest.raises(FileExistsError):
        package.normalize_linux_permissions(source, destination)
