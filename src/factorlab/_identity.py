"""Candidate software identity, never a financial authorization mechanism."""
import hashlib
import importlib.metadata
import os
from pathlib import Path
import subprocess

BASELINE_SHA = '0ec7af5870c54a0ee202fbceeb97b7d87c293411'
MIGRATION_PROTOCOL = 'FACTORLAB_NAMESPACE_MIGRATION_V1'


def git_environment():
    """Bind source queries to their explicit checkout, independent of shell Git overrides."""
    environment = dict(os.environ)
    for name in ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_COMMON_DIR',
                 'GIT_OBJECT_DIRECTORY', 'GIT_ALTERNATE_OBJECT_DIRECTORIES'):
        environment.pop(name, None)
    return environment


def package_root():
    return Path(__file__).resolve().parent


def source_context_root():
    package = package_root()
    candidate = package.parent.parent
    if package == candidate/'src/factorlab' and (candidate/'pyproject.toml').is_file():
        return candidate
    return package.parent


def software_identity():
    package, root = package_root(), source_context_root()
    files = {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
             for p in sorted(package.rglob('*.py')) if '__pycache__' not in p.parts}
    commit = None
    if root/'src/factorlab' == package and (root/'.git').exists():
        try:
            commit = subprocess.check_output(['git','-C',str(root),'rev-parse','HEAD'],
                stderr=subprocess.DEVNULL,text=True,env=git_environment()).strip()
        except (OSError,subprocess.CalledProcessError):
            pass
    try:
        version = importlib.metadata.version('factorlab')
    except importlib.metadata.PackageNotFoundError:
        version = 'UNINSTALLED_SOURCE'
    return {'protocol':MIGRATION_PROTOCOL,'software_name':'FactorLab','package':'factorlab',
            'version':version,'migration_baseline':BASELINE_SHA,'git_commit':commit,
            'source_sha256':files,'identity_is_authorization':False,
            'installation_layout':'SOURCE_CHECKOUT' if root/'src/factorlab' == package else 'INSTALLED_PACKAGE',
            'resource_sha256':{p.relative_to(package).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
                               for p in sorted((package/'resources').glob('*.yaml'))},
            'formal_admission':'FORMAL_ADMISSION_BLOCKED',
            'trust_root_review':'BLOCKED_INDEPENDENT_REVIEW_REQUIRED'}


def assert_migration_admitted():
    from factorlab.security import assert_independent_admission
    assert_independent_admission()


def file_hash(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
