"""Private offline maintenance of the Demo journals (never credential storage)."""

from contextlib import ExitStack, closing, contextmanager, nullcontext
import ctypes
from datetime import datetime, timezone
import errno
import gzip
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3
import stat
import tempfile
from uuid import uuid4
import zlib

from .protocol import SafetyBlocked


_DB_SUFFIXES = {'.sqlite', '.sqlite3', '.db'}
_SIDECARS = ('-wal', '-shm', '-journal')
_QUARANTINE = 'restore-quarantine.json'
_BACKUP_MANIFEST = 'backup-manifest.json'
_RECOVERY_MANIFEST = 'recovery-manifest.json'
_HANDOFF_SOURCE = 'windows-execute-source-sealed'
_DR_SOURCE = 'disaster-recovery-source-sealed'
_TASK_MAILBOX = Path('external/task-mailbox/tasks.sqlite3')
_OBSERVER = Path('external/tradfi-observer')


def _private(path, *, directory=False):
    info = path.lstat()
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if not expected(info.st_mode):
        raise SafetyBlocked(f'private storage requires a regular {"directory" if directory else "file"}: {path}')
    if os.name != 'nt' and (info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise SafetyBlocked(f'storage must be owned by the current user and private: {path}')
    if not directory and info.st_nlink != 1:
        raise SafetyBlocked(f'storage hard links are not allowed: {path}')


def _no_symlinks(path):
    for part in (path, *path.parents):
        if part.is_symlink():
            raise SafetyBlocked(f'storage symlinks are not allowed: {part}')


def _root(root, *, create=False):
    root = Path(os.path.abspath(root))
    _no_symlinks(root)
    if create and not root.exists():
        missing = []
        parent = root
        while not parent.exists():
            missing.append(parent)
            parent = parent.parent
        for directory in reversed(missing):
            directory.mkdir(mode=0o700)
    _private(root, directory=True)
    return root


def _walk_error(error):
    raise error


def _inventory(root):
    databases, files = [], []
    for directory, directories, names in os.walk(root, followlinks=False, onerror=_walk_error):
        for name in directories:
            _private(Path(directory) / name, directory=True)
        for name in names:
            path = Path(directory) / name
            try:
                _private(path)
            except FileNotFoundError:
                if name.endswith(_SIDECARS):
                    continue
                raise
            files.append(path)
            if name == 'session.lock' or name.endswith(_SIDECARS):
                continue
            with path.open('rb') as stream:
                header = stream.read(16)
            if path.suffix in _DB_SUFFIXES or header == b'SQLite format 3\x00':
                databases.append(path)
    return sorted(databases), sorted(files)


def _connect(path, *, writable=False, timeout=0):
    return sqlite3.connect(path.as_uri() + ('?mode=rw' if writable else '?mode=ro'),
                           uri=True, timeout=timeout, isolation_level=None)


def _integrity(path, *, recover=False):
    # The worker lock excludes other sessions, but control commands can still commit.
    with closing(_connect(path, writable=recover, timeout=5 if recover else 0)) as connection:
        if connection.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
            raise SafetyBlocked(f'SQLite integrity check failed: {path}')
        from factorlab.strategies.deployment_receipts import validate_receipt_storage
        validate_receipt_storage(connection)


def storage_metrics(root):
    """Return disk capacity and per-database main/WAL/SHM/journal byte counts."""
    root = _root(root)
    return _storage_metrics(root, *_inventory(root))


def _storage_metrics(root, databases, files):
    sizes = {}
    for path in files:
        try:
            sizes[path] = path.stat().st_size
        except FileNotFoundError:
            if not path.name.endswith(_SIDECARS):
                raise
    records = {}
    for path in databases:
        record = {'database_bytes': sizes[path]}
        for suffix in _SIDECARS:
            record[suffix[1:] + '_bytes'] = sizes.get(Path(str(path) + suffix), 0)
        record['total_bytes'] = sum(record.values())
        records[path.relative_to(root).as_posix()] = record
    usage = shutil.disk_usage(root)
    return {'databases': records, 'database_bytes': sum(r['database_bytes'] for r in records.values()),
            'sidecar_bytes': sum(r['total_bytes'] - r['database_bytes'] for r in records.values()),
            'state_bytes': sum(sizes.values()), 'disk_free_bytes': usage.free, 'disk_bytes': usage.total}


def validate_state(root, min_free_bytes, *, recover=False):
    """Check existing state; recover hot journals only under the caller's worker lock.

    Inspection defaults to read-only and never initializes a database.
    """
    if min_free_bytes < 0:
        raise ValueError('minimum free bytes must be nonnegative')
    root = _root(root)
    databases, files = _inventory(root)
    metrics = _storage_metrics(root, databases, files)
    if metrics['disk_free_bytes'] < min_free_bytes:
        raise SafetyBlocked('insufficient free space for Demo storage')
    for path in databases:
        _integrity(path, recover=recover)
    return metrics


def _sync_directory(path):
    if os.name != 'nt':
        descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def atomic_json(path, payload, *, windows_write_through=False):
    """Durably replace a JSON snapshot with a private same-directory temporary file."""
    path = Path(os.path.abspath(path))
    _root(path.parent)
    _no_symlinks(path)
    if path.exists():
        _private(path)
    encoded = (json.dumps(payload, allow_nan=False, sort_keys=True, separators=(',', ':'), default=str) + '\n').encode('utf-8')
    descriptor, temporary = tempfile.mkstemp(prefix='.' + path.name + '-', dir=path.parent)
    temporary = Path(temporary)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        if windows_write_through and os.name == 'nt':
            move = ctypes.WinDLL('kernel32', use_last_error=True).MoveFileExW
            move.argtypes = (ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint)
            move.restype = ctypes.c_int
            if not move(str(temporary), str(path), 0x8):  # MOVEFILE_WRITE_THROUGH
                raise ctypes.WinError(ctypes.get_last_error())
        else:
            os.replace(temporary, path)
        _sync_directory(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def _binding(path):
    return _validate_binding(json.loads(path.read_text(encoding='utf-8')))


def _validate_binding(value):
    def check(item):
        if isinstance(item, dict):
            for key, child in item.items():
                normalized = key.lower().replace('-', '').replace('_', '')
                if any(word in normalized for word in ('secret', 'password', 'token', 'apikey', 'privatekey')):
                    raise SafetyBlocked('credentials must not be stored in binding.json')
                check(child)
        elif isinstance(item, list):
            for child in item:
                check(child)
    if not isinstance(value, dict):
        raise SafetyBlocked('binding.json must be a JSON object')
    check(value)
    return value


def assert_source_controls_available(root):
    marker = root / _QUARANTINE
    if marker.exists() and json.loads(marker.read_text(encoding='utf-8')).get('reason') in (_HANDOFF_SOURCE, _DR_SOURCE):
        raise SafetyBlocked('Demo Execute source is sealed; send controls to the current owner')


def _publish(staging, destination):
    # POSIX rename can replace an empty directory; use the kernel's no-replace operation.
    if os.name == 'nt':
        os.rename(staging, destination)
    else:
        libc = ctypes.CDLL(None, use_errno=True)
        rename = libc.renameat2
        rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        rename.restype = ctypes.c_int
        if rename(-100, os.fsencode(staging), -100, os.fsencode(destination), 1):
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code), str(destination))
    _sync_directory(destination.parent)


def _destination(source, destination):
    destination = Path(os.path.abspath(destination))
    _no_symlinks(destination)
    _root(destination.parent)
    if destination.exists():
        raise FileExistsError(errno.EEXIST, 'destination already exists', str(destination))
    if source == destination or source in destination.parents:
        raise SafetyBlocked('destination must be outside the source tree')
    return destination


def _copy_databases(root, staging, databases, *, task_mailbox=None, observer_root=None, readers=None):
    for source in databases:
        relative = _snapshot_relative(root, source, task_mailbox, observer_root)
        target = staging / relative
        _root(target.parent, create=True)
        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(descriptor)
        # The writer-freezing connection must not be the backup source: SQLite's
        # backup API waits for a source write transaction to finish.
        source_context = closing(_connect(source)) if readers is None else nullcontext(readers[source])
        with source_context as reader, closing(sqlite3.connect(target)) as writer:
            reader.backup(writer)
            # Keep the snapshot self-contained so read-only integrity checks do
            # not create WAL or SHM files in the published inventory.
            writer.execute('PRAGMA journal_mode=DELETE').fetchone()
        _integrity(target)
        with target.open('r+b') as stream:
            os.fsync(stream.fileno())
    for directory, _, _ in os.walk(staging, topdown=False, onerror=_walk_error):
        _sync_directory(Path(directory))


def _observer_files(root):
    if not root.exists():
        return []
    _, files = _inventory(root)
    return [path for path in files if path.name == 'tradfi-health.json'
            or re.fullmatch(r'daily-\d{4}-\d{2}-\d{2}\.json', path.name)]


def _snapshot_relative(root, path, task_mailbox, observer_root):
    if path == task_mailbox:
        return _TASK_MAILBOX
    if observer_root is not None and observer_root in path.parents:
        return _OBSERVER / path.relative_to(observer_root)
    return path.relative_to(root)


def _snapshot_files(root, observer_root=None):
    return _strategy_files(root) + (_observer_files(observer_root) if observer_root is not None else [])


def _strategy_files(root):
    releases = root / 'strategy-releases'
    if not releases.exists():
        return _observer_files(root / _OBSERVER)
    from factorlab.strategies.package import load_package

    files = []
    for release in sorted(releases.iterdir()):
        # Package installation publishes an immutable directory by rename.
        if release.name.startswith('.staging-'):
            continue
        manifest = load_package(release)
        if manifest['package_id'] != release.name:
            raise SafetyBlocked('strategy release directory differs from its package identity')
        files.extend(release / name for name in ['manifest.json', *manifest['files']])
    return files + _observer_files(root / _OBSERVER)


def file_sha256(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


_COMPRESSION_MANIFEST = 'compression-manifest.json'
MAX_EXPANDED_BYTES = 64 * 1024 ** 3
WORKSPACE_MARGIN = 256 * 1024 ** 2


def _require_space(parent, required):
    available = shutil.disk_usage(parent).free
    if available < required:
        raise SafetyBlocked(f'insufficient snapshot workspace: required_bytes={required} '
                            f'available_bytes={available} deficit_bytes={required - available}')


def cleanup_snapshot_workspaces(parent, name):
    """Remove only one stopped snapshot worker's unpublished workspaces."""
    parent = _root(parent)
    if _snapshot_name(name) != Path(name).name:
        raise SafetyBlocked('workspace cleanup requires a snapshot basename')
    prefixes = ('.snapshot-create-' + name + '.', '.snapshot-expand-' + name + '.',
                '.restore-drill-' + name + '.', '.retention-' + name + '.')
    for path in parent.iterdir():
        if path.name.startswith(prefixes) or path.name == '.' + name + '.partial':
            _no_symlinks(path)
            _private(path, directory=True)
            _inventory(path)
            shutil.rmtree(path)
    _sync_directory(parent)


def _snapshot_name(name):
    if (not isinstance(name, str) or not name or '\\' in name or ':' in name
            or PurePosixPath(name).is_absolute() or PurePosixPath(name).as_posix() != name
            or any(part in ('.', '..') for part in name.split('/'))):
        raise SafetyBlocked('unsafe snapshot inventory path')
    return name


def _compress_snapshot(root, names):
    records = {}
    for name in names:
        source = root / name
        target = root / (name + '.gz')
        size, digest = 0, sha256()
        with source.open('rb') as reader, target.open('xb') as output:
            os.chmod(target, 0o600)
            with gzip.GzipFile(filename='', mode='wb', fileobj=output, mtime=0, compresslevel=6) as writer:
                while block := reader.read(1024 * 1024):
                    size += len(block)
                    digest.update(block)
                    writer.write(block)
            output.flush()
            os.fsync(output.fileno())
        records[name] = dict(path=name + '.gz', bytes=size, sha256=digest.hexdigest(),
                             stored_bytes=target.stat().st_size, stored_sha256=file_sha256(target))
        source.unlink()
    _, files = _inventory(root)
    stored_digests = {record['path']: record['stored_sha256'] for record in records.values()}
    inventory = {}
    for path in files:
        name = path.relative_to(root).as_posix()
        inventory[name] = stored_digests[name] if name in stored_digests else file_sha256(path)
    atomic_json(root / _COMPRESSION_MANIFEST, dict(version=1, codec='gzip', databases=records,
        files=inventory))


@contextmanager
def snapshot_view(root, *, work_parent=None, workspace_copies=1, max_expanded_bytes=MAX_EXPANDED_BYTES):
    """Expand an independently compressed snapshot privately, with bounded output and cleanup.

    The recovery manifest is copied byte-for-byte; its digest remains the fencing identity.
    workspace_copies reserves expansion plus any simultaneously restored SQLite tree.
    """
    root = _root(root)
    marker = root / _COMPRESSION_MANIFEST
    if not marker.exists():
        yield root
        return
    _, files = _inventory(root)
    encoded = json.loads(marker.read_bytes())
    if encoded.get('version') != 1 or encoded.get('codec') != 'gzip':
        raise SafetyBlocked('unsupported snapshot compression manifest')
    records, inventory = encoded['databases'], encoded['files']
    actual = {path.relative_to(root).as_posix(): file_sha256(path) for path in files if path != marker}
    if actual != inventory or not records:
        raise SafetyBlocked('compressed snapshot inventory or digest mismatch')
    stored = set()
    for name, record in records.items():
        _snapshot_name(name)
        if (_snapshot_name(record['path']) != name + '.gz' or name in inventory
                or record['path'] not in inventory or record['path'] in stored
                or type(record['bytes']) is not int or record['bytes'] < 0
                or type(record['stored_bytes']) is not int or record['stored_bytes'] < 0
                or record['stored_bytes'] != (root / record['path']).stat().st_size
                or record['stored_sha256'] != inventory[record['path']]):
            raise SafetyBlocked('invalid compressed database inventory')
        stored.add(record['path'])
    for name in inventory:
        _snapshot_name(name)
    expanded_bytes = sum(record['bytes'] for record in records.values()) + sum(
        (root / name).stat().st_size for name in inventory if name not in stored)
    if expanded_bytes > max_expanded_bytes:
        raise SafetyBlocked('snapshot decompression exceeds the expanded byte limit')
    parent = _root(root.parent if work_parent is None else work_parent)
    _require_space(parent, workspace_copies * expanded_bytes + WORKSPACE_MARGIN)
    with tempfile.TemporaryDirectory(prefix='.snapshot-expand-' + root.name + '.', dir=parent) as temporary:
        expanded = Path(temporary)
        for name in inventory:
            if name in stored:
                continue
            target = expanded / name
            _root(target.parent, create=True)
            with (root / name).open('rb') as reader, target.open('xb') as writer:
                os.chmod(target, 0o600)
                shutil.copyfileobj(reader, writer, 1024 * 1024)
        for name, record in records.items():
            target = expanded / name
            _root(target.parent, create=True)
            digest, count = sha256(), 0
            try:
                with gzip.open(root / record['path'], 'rb') as reader, target.open('xb') as writer:
                    os.chmod(target, 0o600)
                    while block := reader.read(min(1024 * 1024, record['bytes'] - count + 1)):
                        count += len(block)
                        if count > record['bytes']:
                            raise SafetyBlocked('snapshot decompression exceeds declared size')
                        digest.update(block)
                        writer.write(block)
            except (EOFError, gzip.BadGzipFile, zlib.error) as error:
                raise SafetyBlocked('corrupt gzip snapshot') from error
            if count != record['bytes'] or digest.hexdigest() != record['sha256']:
                raise SafetyBlocked('expanded snapshot size or digest mismatch')
        captured = json.loads((expanded / _BACKUP_MANIFEST).read_bytes())
        databases, _ = _inventory(expanded)
        if set(captured['databases']) != set(records):
            raise SafetyBlocked('compressed snapshot database inventory mismatch')
        if (expanded / _RECOVERY_MANIFEST).exists():
            _verify_snapshot(expanded)
        else:
            _verify_database_manifest(expanded, databases)
            expected = set(databases) | set(_strategy_files(expanded)) | {expanded / _BACKUP_MANIFEST}
            expected |= {expanded / name for name in ('binding.json', _QUARANTINE) if (expanded / name).exists()}
            if set(_inventory(expanded)[1]) != expected:
                raise SafetyBlocked('compressed snapshot expanded inventory mismatch')
            for path in databases:
                _integrity(path)
        yield expanded


def verify_snapshot(root, *, max_expanded_bytes=MAX_EXPANDED_BYTES):
    """Verify the complete offsite inventory and SQLite content without opening writers."""
    with snapshot_view(root, max_expanded_bytes=max_expanded_bytes) as expanded:
        if expanded != _root(root):
            return json.loads((expanded / _RECOVERY_MANIFEST).read_bytes())
        return _verify_snapshot(expanded)


def _verify_snapshot(root):
    root = _root(root)
    manifest_path = root / _RECOVERY_MANIFEST
    _private(manifest_path)
    manifest = json.loads(manifest_path.read_bytes())
    databases, files = _inventory(root)
    inventory = set(databases) | set(_strategy_files(root)) | {root / _BACKUP_MANIFEST}
    if (root / 'binding.json').exists():
        _binding(root / 'binding.json')
        inventory.add(root / 'binding.json')
    if (root / _QUARANTINE).exists():
        inventory.add(root / _QUARANTINE)
    if (manifest['version'] != 1 or manifest['market'] not in ('binance', 'alpaca')
            or not databases or set(files) != inventory | {manifest_path}
            or manifest['files'] != {p.relative_to(root).as_posix(): file_sha256(p) for p in inventory}):
        raise SafetyBlocked('offsite snapshot inventory or digest mismatch')
    _verify_database_manifest(root, databases)
    for path in databases:
        _integrity(path)
    return manifest


def _verify_database_manifest(root, databases):
    manifest = json.loads((root / _BACKUP_MANIFEST).read_bytes())
    expected = dict(version=1, databases=[path.relative_to(root).as_posix() for path in databases],
                    binding=(root / 'binding.json').exists())
    observer_files = _observer_files(root / _OBSERVER)
    if observer_files or 'observer_files' in manifest:
        expected['observer_files'] = {path.relative_to(root).as_posix(): file_sha256(path)
                                      for path in observer_files}
    if manifest != expected:
        raise SafetyBlocked('incomplete backup inventory')
    return manifest


def _snapshot_required(root, databases, *, observer_root=None, compressed=False):
    required = sum(path.stat().st_size for path in databases)
    required += sum(path.stat().st_size for path in _snapshot_files(root, observer_root))
    required += sum(Path(str(path) + '-wal').stat().st_size for path in databases
                    if Path(str(path) + '-wal').exists())
    if (root / 'binding.json').exists():
        required += (root / 'binding.json').stat().st_size
    if compressed:
        required += sum(path.stat().st_size + path.stat().st_size // 1000 + 65536
                        for database in databases
                        for path in (database, Path(str(database) + '-wal')) if path.exists())
    return required + WORKSPACE_MARGIN


def _snapshot(root, destination, databases, *, quarantine, task_mailbox=None, observer_root=None, metadata=None,
              compressed=False):
    _require_space(destination.parent, _snapshot_required(root, databases, observer_root=observer_root, compressed=compressed))
    staging = Path(tempfile.mkdtemp(prefix='.snapshot-create-' + destination.name + '.', dir=destination.parent))
    try:
        _copy_databases(root, staging, databases, task_mailbox=task_mailbox, observer_root=observer_root)
        for path in _snapshot_files(root, observer_root):
            relative = _snapshot_relative(root, path, task_mailbox, observer_root)
            target = staging / relative
            _root(target.parent, create=True)
            with path.open('rb') as reader, target.open('xb') as writer:
                os.chmod(target, 0o600)
                shutil.copyfileobj(reader, writer)
                writer.flush()
                os.fsync(writer.fileno())
        binding = root / 'binding.json'
        if binding.exists():
            atomic_json(staging / 'binding.json', _binding(binding))
        source_marker = root / _QUARANTINE
        if quarantine or (source_marker.exists() and not (metadata and metadata['final_target'])):
            reason = 'restored-state-requires-GET-only-recovery'
            marker = json.loads(source_marker.read_bytes()) if source_marker.exists() else {}
            restore_id = marker.get('restore_id') if marker.get('reason') == reason else uuid4().hex
            atomic_json(staging / _QUARANTINE, {'version': 1, 'reason': reason, 'restore_id': restore_id})
        names = sorted(_snapshot_relative(root, path, task_mailbox, observer_root).as_posix()
                       for path in databases)
        _finish_snapshot(staging, destination, names, binding.exists(),
                         metadata if not quarantine else None, compressed=compressed)
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    return destination


def _finish_snapshot(staging, destination, names, binding, metadata, *, compressed=False):
    manifest = dict(version=1, databases=names, binding=binding)
    observer_files = _observer_files(staging / _OBSERVER)
    if observer_files:
        manifest['observer_files'] = {path.relative_to(staging).as_posix(): file_sha256(path)
                                      for path in observer_files}
    atomic_json(staging / _BACKUP_MANIFEST, manifest)
    if metadata is not None:
        _, files = _inventory(staging)
        atomic_json(staging / _RECOVERY_MANIFEST, dict(metadata, version=1,
            files={path.relative_to(staging).as_posix(): file_sha256(path) for path in files}))
    if compressed:
        _compress_snapshot(staging, names)
    for directory, _, _ in os.walk(staging, topdown=False, onerror=_walk_error):
        _sync_directory(Path(directory))
    _publish(staging, destination)


@contextmanager
def periodic_recovery_snapshot(root, destination, market, revision, *, task_mailbox=None, observer_root=None,
                               compressed=False):
    """Pin a coherent periodic cut while stopped; complete it after restarting writers.

    The yielded callable copies pinned WAL transactions and open immutable package
    files. Rollback-journal databases are copied before yielding, since their read
    locks would otherwise block restarted writers. This never seals a DR source.
    """
    root = _root(root)
    destination = _destination(root, destination)
    if observer_root is not None:
        observer_root = _root(observer_root)
    if task_mailbox is not None:
        task_mailbox = Path(os.path.abspath(task_mailbox))
    if market == 'alpaca' and (task_mailbox is not None or observer_root is not None):
        raise SafetyBlocked('external TaskMailbox and observer state belong to Binance')
    staging = destination.with_name('.' + destination.name + '.partial')
    staging.mkdir(mode=0o700)
    try:
        with ExitStack() as pinned:
            readers, files = {}, {}
            with recovery_lock(root, market), _freeze_databases(
                    root, destination, task_mailbox=task_mailbox, observer_root=observer_root, validate=False, compressed=compressed) as databases:
                if not databases:
                    raise SafetyBlocked('the source contains no account databases')
                if (root / _QUARANTINE).exists():
                    raise SafetyBlocked('a periodic snapshot requires an unsealed source')
                metadata = recovery_metadata(market, revision)
                offline = []
                for path in databases:
                    reader = pinned.enter_context(closing(_connect(path)))
                    if reader.execute('PRAGMA journal_mode').fetchone()[0] == 'wal':
                        reader.execute('BEGIN')
                        reader.execute('SELECT count(*) FROM sqlite_schema').fetchone()
                        readers[path] = reader
                    else:
                        reader.close()
                        offline.append(path)
                _copy_databases(root, staging, offline, task_mailbox=task_mailbox, observer_root=observer_root)
                for path in _snapshot_files(root, observer_root):
                    files[_snapshot_relative(root, path, task_mailbox, observer_root)] = pinned.enter_context(path.open('rb'))
                binding = root / 'binding.json'
                has_binding = binding.exists()
                if has_binding:
                    atomic_json(staging / 'binding.json', _binding(binding))
                names = sorted(_snapshot_relative(root, path, task_mailbox, observer_root).as_posix()
                               for path in databases)

            def complete():
                _copy_databases(root, staging, readers, task_mailbox=task_mailbox, observer_root=observer_root, readers=readers)
                # Release WAL end marks as soon as the SQLite bytes are complete.
                for reader in readers.values():
                    reader.close()
                for relative, source in files.items():
                    target = staging / relative
                    _root(target.parent, create=True)
                    with target.open('xb') as writer:
                        os.chmod(target, 0o600)
                        shutil.copyfileobj(source, writer)
                        writer.flush()
                        os.fsync(writer.fileno())
                _finish_snapshot(staging, destination, names, has_binding, metadata, compressed=compressed)
                return destination

            yield complete
    finally:
        if staging.exists():
            shutil.rmtree(staging)


@contextmanager
def _freeze_databases(root, destination, *, task_mailbox=None, observer_root=None, validate=True, compressed=False):
    # The caller owns session.lock. SQLite reservations also exclude concurrent STOP.
    with ExitStack() as stack:
        databases, _ = _inventory(root)
        if task_mailbox is not None:
            _root(task_mailbox.parent)
            _no_symlinks(task_mailbox)
            _private(task_mailbox)
            if task_mailbox == root or root in task_mailbox.parents:
                raise SafetyBlocked('external TaskMailbox must be outside the state root')
            if (root / _TASK_MAILBOX).exists():
                raise SafetyBlocked('external TaskMailbox snapshot path already exists')
            databases.append(task_mailbox)
        if observer_root is not None:
            observer_root = _root(observer_root)
            if observer_root == root or root in observer_root.parents or observer_root in root.parents:
                raise SafetyBlocked('external observer must be disjoint from the state root')
            if (root / _OBSERVER).exists():
                raise SafetyBlocked('external observer snapshot path already exists')
            observation = observer_root / 'observations.sqlite3'
            _private(observation)
            databases.append(observation)
        _require_space(destination.parent, _snapshot_required(root, databases, observer_root=observer_root, compressed=compressed))
        for path in databases:
            connection = stack.enter_context(closing(_connect(path, writable=True)))
            connection.execute('BEGIN IMMEDIATE')
        if validate:
            for path in databases:
                _integrity(path)
        yield databases


def _frozen_snapshot(root, destination, *, quarantine, task_mailbox=None, observer_root=None, compressed=False):
    from .demo_runtime import operator_lock

    root = _root(root)
    destination = _destination(root, destination)
    if observer_root is not None:
        observer_root = _root(observer_root)
    if task_mailbox is not None:
        task_mailbox = Path(os.path.abspath(task_mailbox))
    with operator_lock(root, allow_quarantined=True), _freeze_databases(
        root, destination, task_mailbox=task_mailbox, observer_root=observer_root, compressed=compressed,
    ) as databases:
        if quarantine:
            _verify_database_manifest(root, databases)
        if not quarantine and os.environ.get('FACTORLAB_DR_REVISION'):
            metadata = recovery_metadata('binance', os.environ['FACTORLAB_DR_REVISION'])
            kwargs = dict(quarantine=False, task_mailbox=task_mailbox, observer_root=observer_root, metadata=metadata)
            if compressed:
                kwargs['compressed'] = True
            return _snapshot(root, destination, databases, **kwargs)
        kwargs = dict(quarantine=quarantine, task_mailbox=task_mailbox, observer_root=observer_root)
        if compressed:
            kwargs['compressed'] = True
        return _snapshot(root, destination, databases, **kwargs)


def backup_state(root, dest, *, task_mailbox=None, observer_root=None, compressed=False):
    """Publish an offline, coherent SQLite + binding backup; never copy credentials.

    All operators must be stopped. Active SQLite writers or an operator lock cause
    immediate failure. The destination must not exist, including an empty directory.
    An external TaskMailbox is frozen with the journals and stored at
    external/task-mailbox/tasks.sqlite3. Optional observer evidence is stored at
    external/tradfi-observer; restore never writes to either live external path.
    """
    return _frozen_snapshot(root, dest, quarantine=False, task_mailbox=task_mailbox, observer_root=observer_root, compressed=compressed)


def _publish_expanded_restore(expanded, destination):
    """Publish the privately verified expansion without a second SQLite copy."""
    captured = json.loads((expanded / _BACKUP_MANIFEST).read_bytes())
    source_marker = expanded / _QUARANTINE
    reason = 'restored-state-requires-GET-only-recovery'
    marker = json.loads(source_marker.read_bytes()) if source_marker.exists() else {}
    restore_id = marker.get('restore_id') if marker.get('reason') == reason else uuid4().hex
    atomic_json(source_marker, {'version': 1, 'reason': reason, 'restore_id': restore_id})
    (expanded / _RECOVERY_MANIFEST).unlink(missing_ok=True)
    for path in _inventory(expanded)[1]:
        with path.open('r+b') as stream:
            os.fsync(stream.fileno())
    _finish_snapshot(expanded, destination, captured['databases'], captured['binding'], None)
    return destination


def restore_state(source, dest):
    """Restore without resetting budgets; persist GET-only recovery quarantine."""
    source = _root(source)
    if (source / _COMPRESSION_MANIFEST).exists():
        destination = _destination(source, dest)
        with snapshot_view(source, work_parent=destination.parent) as expanded:
            return _publish_expanded_restore(expanded, destination)
    if (source / _RECOVERY_MANIFEST).exists():
        manifest = verify_snapshot(source)
        return restore_verified_state(source, dest, manifest)
    return _frozen_snapshot(source, dest, quarantine=True)


def recovery_metadata(market, revision, *, final_target=None, configuration_sha256=None):
    if not re.fullmatch('[0-9a-f]{40}', revision):
        raise SafetyBlocked('the deployed Git revision must be a full commit ID')
    return dict(market=market, revision=revision, source_machine=machine_id(),
                captured_at=datetime.now(timezone.utc).isoformat(), final_target=final_target,
                configuration_sha256=configuration_sha256)


def machine_id():
    identity = Path('/etc/machine-id').read_text(encoding='ascii').strip()
    if not re.fullmatch('[0-9a-f]{32}', identity):
        raise SafetyBlocked('a unique Linux machine ID is required')
    return identity


def recovery_lock(root, market):
    if market == 'alpaca':
        from factorlab.integrations.alpaca.cloud_runtime import owner_lock
        return owner_lock(root, allow_quarantined=True)
    from .demo_runtime import operator_lock
    return operator_lock(root, allow_quarantined=True)


def recovery_snapshot(root, destination, market, revision, *, task_mailbox=None, observer_root=None,
                      final_target=None, configuration_sha256=None, replication_capture=None,
                      compressed=False):
    """Capture the frozen internal ledger. A final snapshot durably seals its source.

    replication_capture(databases) runs under the same writer freeze as SQLite
    backup and returns immutable replication metadata for the recovery manifest.
    """
    root = _root(root)
    destination = _destination(root, destination)
    if observer_root is not None:
        observer_root = _root(observer_root)
    if task_mailbox is not None:
        task_mailbox = Path(os.path.abspath(task_mailbox))
    if market == 'alpaca' and (task_mailbox is not None or observer_root is not None):
        raise SafetyBlocked('external TaskMailbox and observer state belong to Binance')
    with recovery_lock(root, market):
        metadata = recovery_metadata(market, revision, final_target=final_target,
                                     configuration_sha256=configuration_sha256)
        marker = root / _QUARANTINE
        if marker.exists():
            _private(marker)
            seal = json.loads(marker.read_bytes())
            if (not final_target or seal['reason'] != _DR_SOURCE or seal['destination'] != str(destination)
                    or any(seal['metadata'][key] != metadata[key] for key in metadata if key != 'captured_at')):
                raise SafetyBlocked('source is quarantined or sealed for another transfer')
            metadata = seal['metadata']
        with _freeze_databases(root, destination, task_mailbox=task_mailbox, observer_root=observer_root, compressed=compressed) as databases:
            if not databases:
                raise SafetyBlocked('the source contains no account databases')
            if replication_capture is not None:
                replication = replication_capture(databases)
                if 'replication' in metadata and metadata['replication'] != replication:
                    raise SafetyBlocked('sealed source replication connection point changed')
                metadata = dict(metadata, replication=replication)
            if final_target and not marker.exists():
                atomic_json(marker, dict(version=1, reason=_DR_SOURCE,
                                         destination=str(destination), metadata=metadata))
            return _snapshot(root, destination, databases, quarantine=False,
                             task_mailbox=task_mailbox, observer_root=observer_root, metadata=metadata, compressed=compressed)


def restore_verified_state(source, dest, manifest):
    """Copy a verified, published snapshot without locking or changing the backup itself."""
    source = _root(source)
    destination = _destination(source, dest)
    if (source / _COMPRESSION_MANIFEST).exists():
        with snapshot_view(source, work_parent=destination.parent) as expanded:
            if json.loads((expanded / _RECOVERY_MANIFEST).read_bytes()) != manifest:
                raise SafetyBlocked('recovery manifest differs from the verified snapshot')
            return _publish_expanded_restore(expanded, destination)
    captured = json.loads((source / _BACKUP_MANIFEST).read_bytes())
    databases = [source / name for name in captured['databases']]
    if any(name not in manifest['files'] for name in captured['databases']):
        raise SafetyBlocked('database inventory differs from the verified manifest')
    return _snapshot(source, destination, databases, quarantine=True)
