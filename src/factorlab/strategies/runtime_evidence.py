"""Publication boundaries and namespace witnesses for Linux runtime evidence."""
import os
from pathlib import Path
import sys


def publication_is_immutable(roots):
    """Require root-owned artifacts and ancestors not writable by runtime users.

    Privileged publishers must serialize deployment and retention and must not
    modify published environments in place. A root execution account cannot use
    this boundary; it follows the complete owner-locked verification path.
    """
    if sys.platform != 'linux' or os.geteuid() == 0:
        return False
    pending = [(Path(path).absolute(), True) for path in roots]
    visited = set()
    while pending:
        path, recursive = pending.pop()
        if (path, recursive) in visited:
            continue
        visited.add((path, recursive))
        info = path.lstat()
        if info.st_uid != 0 or not path.is_symlink() and info.st_mode & 0o022:
            return False
        if path.parent != path:
            pending.append((path.parent, False))
        if path.is_symlink():
            pending.append((path.resolve(strict=True), recursive))
        elif recursive and path.is_dir():
            pending.extend((child, True) for child in path.iterdir())
    return True


def artifact_generation(roots):
    """Track namespace changes within an immutable publication boundary.

    This is not a byte proof for mutable files: rapid same-size writes can
    preserve stat fields. Mutable environments require full verification, and
    package contents are reverified separately with the existing package reader.
    """
    if sys.platform != 'linux':
        raise ValueError('shared runtime evidence requires Linux file generations')
    pending = [Path(path).absolute() for path in roots]
    entries = {}
    while pending:
        path = pending.pop()
        key = str(path)
        if key in entries:
            continue
        info = path.lstat()
        entries[key] = [info.st_dev, info.st_ino, info.st_mode, info.st_size,
                        info.st_mtime_ns, info.st_ctime_ns]
        if path.is_symlink():
            pending.append(path.resolve(strict=True))
        elif path.is_dir():
            pending.extend(path.iterdir())
    return entries


def require_artifacts(generation, roots):
    if artifact_generation(roots) != generation:
        raise ValueError('runtime preparation artifacts changed')
