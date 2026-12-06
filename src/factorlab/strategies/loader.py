"""Pinned, trusted Python files/packages loaded only by clean one-shot worker processes."""
import atexit
from dataclasses import asdict
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import weakref

from factorlab.trading.storage import dumps, decode
from .model import model_effective_at, require_model_effective
from .protocol import (MAX_REQUEST_BYTES, StrategySpecV2, V1, V2, json_value, read_spec,
                       read_decision, spec_payload)

WORKER = Path(__file__).with_name('worker.py')
SOURCE_ROOT = Path(__file__).resolve().parents[2]
_MAX_RESPONSE_BYTES = 4 * 1024 * 1024
_MAX_STDERR_BYTES = 64 * 1024
_DEFAULT_HOST_POOL_MAX = 1
_DEFAULT_VM_POOL_MAX = 2

_IDENTITY_LOCK = threading.Lock()
_IDENTITY_CACHE = None  # (dir_mtimes, file_stats, digest)

_VM_LOCAL_LOCK = threading.Lock()
_VM_LOCAL_HELD: set[Path] = set()


def worker_vm_limit() -> int | None:
    """Optional VM-wide concurrency cap across co-located host processes."""
    raw = os.environ.get('FACTORLAB_STRATEGY_WORKER_VM_MAX')
    lock_dir = os.environ.get('FACTORLAB_STRATEGY_WORKER_LOCK_DIR')
    if raw is None or not raw.strip():
        if lock_dir and lock_dir.strip():
            return _DEFAULT_VM_POOL_MAX
        return None
    try:
        return max(1, int(raw))
    except ValueError:
        return _DEFAULT_VM_POOL_MAX


def worker_vm_lock_dir() -> Path | None:
    """Shared lock directory for VM-wide cross-process worker concurrency capping."""
    vm_limit = worker_vm_limit()
    if vm_limit is None:
        return None
    raw_dir = os.environ.get('FACTORLAB_STRATEGY_WORKER_LOCK_DIR')
    if raw_dir and raw_dir.strip():
        return Path(raw_dir).resolve()
    suffix = str(os.getuid()) if hasattr(os, 'getuid') else 'local'
    return (Path(tempfile.gettempdir()) / f'factorlab-worker-slots-{suffix}').resolve()


def worker_pool_limit() -> int:
    """Per-host-process concurrency cap (default 1 so Binance+Alpaca sum to <=2 on 2 vCPU/1 GiB VMs)."""
    raw = os.environ.get('FACTORLAB_STRATEGY_WORKER_POOL_MAX')
    if raw is None or not raw.strip():
        host_limit = _DEFAULT_HOST_POOL_MAX
    else:
        try:
            host_limit = max(1, int(raw))
        except ValueError:
            host_limit = _DEFAULT_HOST_POOL_MAX
    vm_limit = worker_vm_limit()
    if vm_limit is not None:
        return min(host_limit, vm_limit)
    return host_limit


def _scan_runtime_tree():
    root = SOURCE_ROOT / 'factorlab'
    dir_mtimes = []
    files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d != '__pycache__')
        try:
            d_st = os.stat(dirpath)
        except OSError:
            continue
        dir_mtimes.append((dirpath, d_st.st_mtime_ns))
        for name in sorted(filenames):
            if name.endswith('.py'):
                full = os.path.join(dirpath, name)
                files.append(full)
    files.sort()
    return dir_mtimes, files


def _stat_matches(dir_mtimes, file_stats) -> bool:
    for dirpath, expected_mtime in dir_mtimes:
        try:
            if os.stat(dirpath).st_mtime_ns != expected_mtime:
                return False
        except OSError:
            return False
    for path, expected_mtime, expected_size in file_stats:
        try:
            st = os.stat(path)
        except OSError:
            return False
        if st.st_mtime_ns != expected_mtime or st.st_size != expected_size:
            return False
    return True


def runtime_identity():
    global _IDENTITY_CACHE
    with _IDENTITY_LOCK:
        cached = _IDENTITY_CACHE
        if cached is not None and _stat_matches(cached[0], cached[1]):
            return cached[2]
        dir_mtimes, files = _scan_runtime_tree()
        file_stats = []
        parts = []
        for path in files:
            st = os.stat(path)
            with open(path, 'rb') as fh:
                data = fh.read()
            parts.append(sha256(data).hexdigest())
            file_stats.append((path, st.st_mtime_ns, st.st_size))
        digest = sha256(''.join(parts).encode()).hexdigest()
        _IDENTITY_CACHE = (tuple(dir_mtimes), tuple(file_stats), digest)
        return digest


def _binding_spec(spec):
    if isinstance(spec, StrategySpecV2):
        return spec_payload(spec)
    payload = asdict(spec)
    if not spec.historical_observations:
        del payload['historical_observations']
    return payload


class StrategyWorkerError(ValueError):
    pass


class StrategyPackageError(StrategyWorkerError):
    """An installed strategy package could not be loaded by an instance."""


def _close_proc_streams(proc: subprocess.Popen):
    """Idempotently close subprocess pipes only after the child has exited."""
    for stream in (proc.stdin, proc.stdout, proc.stderr):
        if stream is not None:
            try:
                if not stream.closed:
                    stream.close()
            except (OSError, ValueError):
                pass


def _terminate_and_reap(
    proc: subprocess.Popen | None,
    *,
    close_streams: bool = True,
    terminate_timeout: float = 0.5,
):
    """Ensure child process has strictly exited BEFORE closing pipe streams.

    Never closes stdin/stdout/stderr while the child may still be alive: a helper
    thread blocked on a full OS pipe holds the buffered stream lock until the
    child exits and the kernel breaks the pipe.
    """
    if proc is None:
        return
    try:
        if proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
            try:
                proc.wait(timeout=terminate_timeout)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                except OSError:
                    pass
                proc.wait(timeout=5.0)
        if proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
            proc.wait(timeout=5.0)
    except OSError:
        pass
    if close_streams:
        _close_proc_streams(proc)


class _VmSlotLease:
    """Crash-safe OS file-lock lease enforcing VM-wide concurrency across host processes."""

    def __init__(self, path: Path, handle):
        self._path = path
        self._handle = handle
        self._released = False

    def release(self):
        if self._released:
            return
        self._released = True
        try:
            self._handle.seek(0)
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(self._handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            try:
                self._handle.close()
            except OSError:
                pass
            with _VM_LOCAL_LOCK:
                _VM_LOCAL_HELD.discard(self._path)


def _try_acquire_vm_slot(slot_path: Path) -> _VmSlotLease | None:
    with _VM_LOCAL_LOCK:
        if slot_path in _VM_LOCAL_HELD:
            return None
        _VM_LOCAL_HELD.add(slot_path)
    handle = None
    try:
        handle = slot_path.open('a+b', buffering=0)
        handle.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return _VmSlotLease(slot_path, handle)
    except BlockingIOError:
        if handle is not None:
            try:
                handle.close()
            except OSError:
                pass
        with _VM_LOCAL_LOCK:
            _VM_LOCAL_HELD.discard(slot_path)
        return None
    except OSError as error:
        if handle is not None:
            try:
                handle.close()
            except OSError:
                pass
        with _VM_LOCAL_LOCK:
            _VM_LOCAL_HELD.discard(slot_path)
        if os.name == 'nt' and error.errno in {13, 36}:
            return None
        raise


def _acquire_vm_slot(lock_dir: Path, vm_limit: int, *, deadline: float, cancel_check) -> _VmSlotLease:
    lock_dir.mkdir(parents=True, exist_ok=True)
    if os.name != 'nt' and not os.environ.get('FACTORLAB_STRATEGY_WORKER_LOCK_DIR'):
        try:
            os.chmod(lock_dir, 0o700)
        except OSError:
            pass
    slot_paths = [lock_dir / f'worker-slot-{idx}.lock' for idx in range(vm_limit)]
    backoff = 0.005
    while True:
        if cancel_check():
            raise StrategyWorkerError('strategy loader is closed')
        for slot_path in slot_paths:
            lease = _try_acquire_vm_slot(slot_path)
            if lease is not None:
                return lease
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise StrategyWorkerError('strategy worker timed out')
        time.sleep(min(backoff, remaining))
        backoff = min(0.05, backoff * 1.5)


class _ExecutionSlot:
    """Tracks one reserved execution capacity unit from reservation through confirmed reap."""

    def __init__(self, strategy: 'LoadedStrategy'):
        self.strategy = strategy
        self.lock = threading.Lock()
        self.proc: subprocess.Popen | None = None
        self.cancelled = False

    def cancel_and_terminate(self, *, force: bool = False):
        with self.lock:
            self.cancelled = True
            proc = self.proc
            if proc is not None and proc.poll() is None:
                try:
                    if force:
                        proc.kill()
                    else:
                        proc.terminate()
                except OSError:
                    pass


class _WorkerCapacityPool:
    """Atomically reserves, tracks, and releases bounded one-shot worker slots.

    Lock ordering invariant: never acquire _cond while holding slot.lock.
    Capacity is released ONLY after the OS child process has confirmed exit.
    """

    def __init__(self):
        self._cond = threading.Condition(threading.Lock())
        self._reserved: set[_ExecutionSlot] = set()
        self._shutting_down = threading.Event()

    def is_shutting_down(self) -> bool:
        return self._shutting_down.is_set()

    def acquire(self, strategy: 'LoadedStrategy', *, limit: int, deadline: float) -> _ExecutionSlot:
        with self._cond:
            while (len(self._reserved) >= limit
                   and not strategy._closed
                   and not self._shutting_down.is_set()):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise StrategyWorkerError('strategy worker timed out')
                self._cond.wait(timeout=remaining)
            if strategy._closed or self._shutting_down.is_set():
                raise StrategyWorkerError('strategy loader is closed')
            slot = _ExecutionSlot(strategy)
            self._reserved.add(slot)
            strategy._active_slots.add(slot)
            return slot

    def release(self, slot: _ExecutionSlot):
        with self._cond:
            self._reserved.discard(slot)
            slot.strategy._active_slots.discard(slot)
            self._cond.notify_all()

    def close_strategy(self, strategy: 'LoadedStrategy'):
        with self._cond:
            strategy._closed = True
            slots = list(strategy._active_slots)
            self._cond.notify_all()
        for slot in slots:
            slot.cancel_and_terminate(force=False)
        soft_deadline = time.monotonic() + 0.5
        with self._cond:
            while strategy._active_slots:
                remaining = soft_deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._cond.wait(timeout=remaining)
            stubborn = list(strategy._active_slots)
        if stubborn:
            for slot in stubborn:
                slot.cancel_and_terminate(force=True)
            hard_deadline = time.monotonic() + 4.0
            with self._cond:
                while strategy._active_slots:
                    remaining = hard_deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    self._cond.wait(timeout=remaining)

    def shutdown_all(self):
        with self._cond:
            self._shutting_down.set()
            slots = list(self._reserved)
            self._cond.notify_all()
        for slot in slots:
            slot.cancel_and_terminate(force=False)
        soft_deadline = time.monotonic() + 0.5
        with self._cond:
            while self._reserved:
                remaining = soft_deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._cond.wait(timeout=remaining)
            stragglers = list(self._reserved)
        if stragglers:
            for slot in stragglers:
                slot.cancel_and_terminate(force=True)
            hard_deadline = time.monotonic() + 4.0
            with self._cond:
                while self._reserved:
                    remaining = hard_deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    self._cond.wait(timeout=remaining)
            for slot in list(stragglers):
                with slot.lock:
                    proc = slot.proc
                _terminate_and_reap(proc)

    def active_count(self) -> int:
        with self._cond:
            return len(self._reserved)

    def live_pids(self) -> tuple[int, ...]:
        with self._cond:
            slots = list(self._reserved)
        pids = []
        for slot in slots:
            with slot.lock:
                proc = slot.proc
                if proc is not None and proc.poll() is None:
                    pids.append(proc.pid)
        return tuple(pids)


_WORKER_POOL = _WorkerCapacityPool()
atexit.register(_WORKER_POOL.shutdown_all)


def active_worker_count() -> int:
    """Return the number of currently reserved worker slots in this host process."""
    return _WORKER_POOL.active_count()


def live_worker_pids() -> tuple[int, ...]:
    """Return PIDs of currently alive strategy worker subprocesses in this host process."""
    return _WORKER_POOL.live_pids()


def _communicate_bounded(proc: subprocess.Popen, payload_bytes: bytes, *, deadline: float) -> tuple[bytes, bool]:
    stdout_chunks: list[bytes] = []
    oversized = False

    def _read_stdout():
        nonlocal oversized
        total = 0
        try:
            while True:
                chunk = proc.stdout.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > _MAX_RESPONSE_BYTES:
                    oversized = True
                    try:
                        proc.terminate()
                    except OSError:
                        pass
                    break
                stdout_chunks.append(chunk)
        except (OSError, ValueError):
            pass

    def _drain_stderr():
        total = 0
        try:
            while True:
                chunk = proc.stderr.read(8192)
                if not chunk:
                    break
                total += len(chunk)
                if total > _MAX_STDERR_BYTES:
                    # Keep draining without buffering to avoid pipe deadlock.
                    continue
        except (OSError, ValueError):
            pass

    def _write_stdin():
        try:
            if proc.stdin is not None:
                proc.stdin.write(payload_bytes)
                proc.stdin.flush()
        except (OSError, ValueError):
            pass
        finally:
            if proc.stdin is not None:
                try:
                    proc.stdin.close()
                except (OSError, ValueError):
                    pass

    t_out = threading.Thread(target=_read_stdout, name='factorlab-worker-stdout', daemon=True)
    t_err = threading.Thread(target=_drain_stderr, name='factorlab-worker-stderr', daemon=True)
    t_in = threading.Thread(target=_write_stdin, name='factorlab-worker-stdin', daemon=True)
    t_out.start()
    t_err.start()
    t_in.start()

    timed_out = False
    try:
        remaining = max(0.01, deadline - time.monotonic())
        try:
            proc.wait(timeout=remaining)
        except subprocess.TimeoutExpired:
            timed_out = True
    finally:
        # Strictly terminate/kill and reap child BEFORE joining IO threads and closing streams.
        _terminate_and_reap(proc, close_streams=False)
        t_in.join(timeout=2.0)
        t_out.join(timeout=2.0)
        t_err.join(timeout=2.0)
        _close_proc_streams(proc)

    if timed_out:
        raise StrategyWorkerError('strategy worker timed out')
    return b''.join(stdout_chunks), oversized


class LoadedStrategy:
    """No user module is imported into the caller, including during discovery.

    Packages are local, versioned directories with a strategy.json manifest and
    Python sources. No installation hooks, dependency downloads or entrypoints.
    Every request runs in a fresh, bounded one-shot worker subprocess so module
    globals, class attributes, submodules, and interpreter state never leak.
    """

    def __init__(self, path, *, trusted=False, timeout=15, class_name=None,
                 version=None, parameters=None):
        if trusted is not True:
            raise ValueError('explicit trusted=True is required for Python strategy code')
        self.timeout = timeout
        self._closed = False
        self._persistent = False
        self._persistent_session = None
        self.last_worker_receipt = None
        self._active_slots: set[_ExecutionSlot] = set()
        self._finalizer = weakref.finalize(self, _cleanup_slots, self._active_slots)
        self._model_payload = None
        self._model_effective_at = None
        path = Path(path).resolve()
        self.manifest_path = path / 'strategy.json' if path.is_dir() else path
        manifest = (dict(file=path.name, **{'class': class_name}, version=version,
                         parameters=parameters or {}) if path.suffix == '.py' else
                    json.loads(self.manifest_path.read_text(encoding='utf-8')))
        if set(manifest) - {'file', 'class', 'version', 'parameters', 'sha256', 'package',
                            'runtime_profile', 'calendar_timezone'} or not {
                'file', 'class', 'version', 'parameters'} <= set(manifest):
            raise ValueError('strategy manifest requires file, class, version, parameters')
        if (not isinstance(manifest['version'], str) or not manifest['version']
                or not isinstance(manifest['class'], str) or not manifest['class'].isidentifier()
                or not isinstance(manifest['parameters'], dict)):
            raise ValueError('invalid strategy manifest')
        self.manifest = json_value(manifest)
        root = self.manifest_path.parent
        source = (root / manifest['file']).resolve()
        if not source.is_relative_to(root) or source.suffix != '.py' or not source.is_file():
            raise ValueError('strategy source must be a local Python file below the manifest')
        paths = sorted(root.rglob('*.py')) if manifest.get('package', False) else [source]
        if any(p.is_symlink() or not p.resolve().is_relative_to(root) for p in paths):
            raise ValueError('strategy package cannot contain linked sources')
        self.sources = {p.relative_to(root).as_posix(): p.read_text(encoding='utf-8') for p in paths}
        self.code_sha256 = sha256(json.dumps(self.sources, sort_keys=True).encode()).hexdigest()
        if manifest.get('sha256', self.code_sha256) != self.code_sha256:
            raise ValueError('strategy code identity changed')
        self.spec = read_spec(self._call('describe'))
        if self.spec.version != manifest['version']:
            self.close()
            raise ValueError('strategy version differs from manifest')
        self.binding = dict(protocol=V2 if isinstance(self.spec, StrategySpecV2) else V1, spec=_binding_spec(self.spec),
            configuration=manifest['parameters'], code_sha256=self.code_sha256,
            entrypoint=manifest['file'] + ':' + manifest['class'],
            runtime_sha256=runtime_identity())

    @classmethod
    def from_strategy_package(cls, release_dir, manifest=None, *, trusted=False, timeout=15, qualify=None,
                              demo_validation=False, persistent=False):
        """Load a verified S03 StrategyPackage using the S01 isolated worker process.

        Production callers use the default one-shot worker (``persistent=False``).
        Research replay may opt into a package-bound isolated persistent worker
        subprocess (``persistent=True``) to amortize interpreter and dependency
        startup across sequential decisions of one replay run.
        """
        if trusted is not True:
            raise ValueError('explicit trusted=True is required for Python strategy code')
        try:
            return cls._from_strategy_package(release_dir, manifest, timeout=timeout, qualify=qualify,
                                             demo_validation=demo_validation, persistent=bool(persistent))
        except (OSError, ValueError, TypeError, KeyError, ArithmeticError) as error:
            raise StrategyPackageError(str(error)) from error

    @classmethod
    def _from_strategy_package(cls, release_dir, manifest, *, timeout, qualify, demo_validation,
                               persistent=False):
        from .package import (
            digest,
            manifest_spec,
            model_identity,
            package_entrypoint_file,
            read_package,
            validate_manifest,
            verify_packaged_model_artifact,
        )
        root = Path(release_dir).resolve()
        installed, payload = read_package(root, qualify=qualify)
        if installed.get('validation_scope') == 'DEMO_ONLY' and not demo_validation:
            raise ValueError('Demo-only package requires a simulation execution owner')
        if manifest is not None:
            validate_manifest(manifest, qualify=qualify)
            if manifest != installed:
                raise ValueError('strategy package manifest differs from installed release')
        if installed['interface'] not in {V1, V2}:
            raise ValueError('decision StrategyPackage required')
        component_runtime = installed['evidence'].get('component_runtime_sha256')
        if component_runtime is not None and component_runtime != runtime_identity():
            raise ValueError('component runtime differs from StrategyPackage evidence')
        entry_file, class_name = package_entrypoint_file(installed)
        instance = cls.__new__(cls)
        instance.timeout = timeout
        instance._closed = False
        instance._persistent = bool(persistent)
        instance._persistent_session = None
        instance.last_worker_receipt = None
        instance._active_slots = set()
        instance._finalizer = weakref.finalize(instance, _cleanup_slots, instance._active_slots)
        instance.manifest_path = root / 'manifest.json'
        instance.package_manifest = json_value(installed)
        instance.manifest = json_value(dict(
            file=entry_file,
            **{'class': class_name},
            version=installed['strategy_version'],
            parameters=installed['configuration'],
            package=bool(installed.get('package', False)),
            dependencies=list(installed['dependencies']),
        ))
        instance._model_payload = None
        instance._model_effective_at = None
        if 'model' in installed:
            declaration = installed['model']
            instance.manifest['model'] = declaration
            instance._model_payload = payload.pop(declaration['file'])
            instance._model_effective_at = model_effective_at(declaration)
        if 'runtime_profile' in installed:
            instance.manifest['runtime_profile'] = installed['runtime_profile']
        if installed['interface'] == V2:
            schedule = installed['requirements']['schedule']
            if schedule['kind'] == 'calendar':
                instance.manifest['calendar_timezone'] = schedule['timezone']
        instance.sources = {name: data.decode('utf-8').replace('\r\n', '\n').replace('\r', '\n')
                            for name, data in sorted(payload.items())}
        instance.code_sha256 = sha256(json.dumps(instance.sources, sort_keys=True).encode()).hexdigest()
        # Validate declared frozen model_artifact strictly via pure AST BEFORE spawning any worker or importing code.
        if 'model_artifact' in installed:
            verify_packaged_model_artifact(installed, instance.sources)
        try:
            instance.spec = read_spec(instance._call('describe'))
            if isinstance(instance.spec, StrategySpecV2) != (installed['interface'] == V2):
                raise ValueError('strategy/package protocol mismatch')
            if instance.spec.strategy_id != installed['strategy_id']:
                raise ValueError('strategy_id differs from StrategyPackage manifest')
            if instance.spec.version != installed['strategy_version']:
                raise ValueError('strategy_version differs from StrategyPackage manifest')
            if installed['interface'] == V2:
                if instance.spec != manifest_spec(installed):
                    raise ValueError('strategy requirements differ from StrategyPackage manifest')
            else:
                if instance.spec.state_version != str(installed['state_version']):
                    raise ValueError('state_version differs from StrategyPackage manifest')
                if installed.get('execution_mode') is not None and instance.spec.decision_kind != installed['execution_mode']:
                    raise ValueError('execution_mode differs from StrategySpec decision_kind')
                if installed['symbol'] not in instance.spec.symbols:
                    raise ValueError('strategy package symbol unsupported by StrategySpec')
                interval_seconds = installed.get('interval_seconds', 60)
                if interval_seconds not in instance.spec.intervals:
                    raise ValueError('strategy package interval unsupported by StrategySpec')
        except Exception:
            instance.close()
            raise
        instance.binding = dict(
            protocol=installed['interface'],
            package_id=installed['package_id'],
            code_commit=installed['code_commit'],
            spec=_binding_spec(instance.spec),
            configuration=installed['configuration'],
            code_sha256=instance.code_sha256,
            entrypoint=installed['entrypoint'],
            runtime_sha256=runtime_identity(),
            evidence_sha256=digest(installed['evidence']),
        )
        if 'model' in installed:
            instance.binding['model'] = model_identity(installed)
        return instance

    def _call(self, operation, event=None, state=None):
        if getattr(self, '_persistent', False):
            return self._call_persistent(operation, event, state)
        requested_at = time.monotonic_ns()
        self.last_worker_receipt = None
        request = dict(operation=operation, manifest=self.manifest, event=event, state=state)
        payload_bytes = dumps(request).encode('utf-8')
        if len(payload_bytes) > MAX_REQUEST_BYTES:
            raise StrategyWorkerError('strategy request exceeds size limit')
        deadline = time.monotonic() + float(self.timeout)
        pool_limit = worker_pool_limit()
        slot = _WORKER_POOL.acquire(self, limit=pool_limit, deadline=deadline)
        vm_lease = None
        proc = None
        receipt = dict(operation=operation, requested_monotonic_ns=requested_at,
                       requested_at=time.time(), parent_pid=os.getpid(), code_sha256=self.code_sha256,
                       package_id=getattr(self, 'package_manifest', {}).get('package_id'),
                       telemetry=None, outcome='failed')
        try:
            vm_limit = worker_vm_limit()
            if vm_limit is not None:
                lock_dir = worker_vm_lock_dir()
                assert lock_dir is not None
                vm_lease = _acquire_vm_slot(
                    lock_dir,
                    vm_limit,
                    deadline=deadline,
                    cancel_check=lambda: self._closed or slot.cancelled or _WORKER_POOL.is_shutting_down(),
                )
            with tempfile.TemporaryDirectory(prefix='factorlab-strategy-') as directory:
                root = Path(directory)
                for name, source in self.sources.items():
                    dest = root / name
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_text(source, encoding='utf-8')
                if self._model_payload is not None:
                    dest = root / self.manifest['model']['file']
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(self._model_payload)
                # No inherited environment, user HOME, current directory, handles,
                # PYTHONPATH, cloud credentials or Demo credential store location.
                environment = {key: os.environ[key] for key in ('SYSTEMROOT', 'WINDIR') if key in os.environ}
                # Bound native pools before importing numerical dependencies.
                environment.update(OPENBLAS_NUM_THREADS='1', MKL_NUM_THREADS='1',
                                   OMP_NUM_THREADS='1', NUMEXPR_NUM_THREADS='1')

                with slot.lock:
                    if self._closed or slot.cancelled or _WORKER_POOL.is_shutting_down():
                        raise StrategyWorkerError('strategy loader is closed')
                    if time.monotonic() >= deadline:
                        raise StrategyWorkerError('strategy worker timed out')
                    spawn_requested_at = time.monotonic_ns()
                    proc = subprocess.Popen(
                        [sys.executable, '-I', '-B', str(WORKER), str(SOURCE_ROOT), str(root)],
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        cwd=root,
                        env=environment,
                        close_fds=True,
                    )
                    slot.proc = proc
                    receipt.update(
                        pid=proc.pid, spawn_requested_monotonic_ns=spawn_requested_at,
                        spawned_monotonic_ns=time.monotonic_ns())

                stdout_bytes, oversized = _communicate_bounded(proc, payload_bytes, deadline=deadline)
                returncode = proc.returncode
                _terminate_and_reap(proc)
                receipt['reaped_monotonic_ns'] = time.monotonic_ns()
                receipt['returncode'] = proc.returncode
                proc = None

                if self._closed or slot.cancelled:
                    raise StrategyWorkerError('strategy loader is closed')
                if returncode or oversized or len(stdout_bytes) > _MAX_RESPONSE_BYTES:
                    raise StrategyWorkerError('strategy worker failed (no decision committed)')
                try:
                    response = decode(json.loads(stdout_bytes.decode('utf-8')))
                    receipt['telemetry'] = response.get('telemetry')
                    if response.get('error'):
                        raise StrategyWorkerError(response['error'])
                    value = response['value']
                    receipt['outcome'] = 'succeeded'
                    return value
                except (KeyError, UnicodeDecodeError, json.JSONDecodeError) as error:
                    raise StrategyWorkerError('invalid strategy worker response') from error
        finally:
            if proc is not None:
                _terminate_and_reap(proc)
                receipt['reaped_monotonic_ns'] = time.monotonic_ns()
                receipt['returncode'] = proc.returncode
            receipt['completed_monotonic_ns'] = time.monotonic_ns()
            self.last_worker_receipt = receipt
            with slot.lock:
                slot.proc = None
            if vm_lease is not None:
                vm_lease.release()
            _WORKER_POOL.release(slot)
            monitor_dir = os.environ.get('FACTORLAB_WORKER_RECEIPT_DIR')
            if monitor_dir:
                from factorlab._filesystem import record_worker_receipt
                record_worker_receipt(monitor_dir, dict(receipt, observed_at=time.time()))

    def _ensure_persistent_session(self):
        session = self._persistent_session
        if session is not None and session.proc.poll() is None:
            return session, None
        self._close_persistent_session()
        tempdir = tempfile.TemporaryDirectory(prefix='factorlab-strategy-research-')
        root = Path(tempdir.name)
        for name, source in self.sources.items():
            dest = root / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(source, encoding='utf-8')
        if self._model_payload is not None:
            dest = root / self.manifest['model']['file']
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(self._model_payload)
        environment = {key: os.environ[key] for key in ('SYSTEMROOT', 'WINDIR') if key in os.environ}
        environment.update(OPENBLAS_NUM_THREADS='1', MKL_NUM_THREADS='1',
                           OMP_NUM_THREADS='1', NUMEXPR_NUM_THREADS='1')
        spawn_requested_at = time.monotonic_ns()
        proc = subprocess.Popen(
            [sys.executable, '-I', '-B', str(WORKER), str(SOURCE_ROOT), str(root), '--persistent'],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=root,
            env=environment,
            close_fds=True,
        )
        spawned_at = time.monotonic_ns()
        session = _PersistentWorkerSession(proc, tempdir)
        self._persistent_session = session
        return session, (spawn_requested_at, spawned_at)

    def _close_persistent_session(self):
        session = getattr(self, '_persistent_session', None)
        if session is not None:
            self._persistent_session = None
            session.close()

    def _call_persistent(self, operation, event=None, state=None):
        if self._closed or _WORKER_POOL.is_shutting_down():
            raise StrategyWorkerError('strategy loader is closed')
        requested_at = time.monotonic_ns()
        self.last_worker_receipt = None
        request = dict(operation=operation, manifest=self.manifest, event=event, state=state)
        payload_bytes = dumps(request).encode('utf-8')
        if len(payload_bytes) > MAX_REQUEST_BYTES or b'\n' in payload_bytes:
            raise StrategyWorkerError('strategy request exceeds size limit')
        deadline = time.monotonic() + float(self.timeout)
        receipt = dict(operation=operation, requested_monotonic_ns=requested_at,
                       requested_at=time.time(), parent_pid=os.getpid(), code_sha256=self.code_sha256,
                       package_id=getattr(self, 'package_manifest', {}).get('package_id'),
                       telemetry=None, outcome='failed', persistent_worker=True)
        try:
            session, spawned = self._ensure_persistent_session()
            now_ns = time.monotonic_ns()
            receipt.update(
                pid=session.proc.pid,
                spawn_requested_monotonic_ns=spawned[0] if spawned else now_ns,
                spawned_monotonic_ns=spawned[1] if spawned else now_ns,
            )
            stdout_line, oversized = session.exchange(payload_bytes + b'\n', deadline=deadline)
            if self._closed:
                self._close_persistent_session()
                raise StrategyWorkerError('strategy loader is closed')
            if oversized or not stdout_line or len(stdout_line) > _MAX_RESPONSE_BYTES:
                self._close_persistent_session()
                raise StrategyWorkerError('strategy worker failed (no decision committed)')
            try:
                response = decode(json.loads(stdout_line.decode('utf-8')))
                receipt['telemetry'] = response.get('telemetry')
                if response.get('error'):
                    self._close_persistent_session()
                    raise StrategyWorkerError(response['error'])
                value = response['value']
                receipt['outcome'] = 'succeeded'
                return value
            except (KeyError, UnicodeDecodeError, json.JSONDecodeError) as error:
                self._close_persistent_session()
                raise StrategyWorkerError('invalid strategy worker response') from error
        except StrategyWorkerError:
            raise
        except Exception as error:
            self._close_persistent_session()
            raise StrategyWorkerError('strategy worker failed (no decision committed)') from error
        finally:
            receipt['completed_monotonic_ns'] = time.monotonic_ns()
            self.last_worker_receipt = receipt

    def close(self):
        self._close_persistent_session()
        _WORKER_POOL.close_strategy(self)
        finalizer = getattr(self, '_finalizer', None)
        if finalizer is not None:
            finalizer.detach()
            self._finalizer = None

    def decide(self, event, state):
        if self._closed:
            raise StrategyWorkerError('strategy loader is closed')
        if runtime_identity() != self.binding['runtime_sha256']:
            raise StrategyWorkerError('strategy runtime code identity changed')
        if isinstance(self.spec, StrategySpecV2):
            from .events import validate_event
            validate_event(event, self.spec)
            self.require_event_time(event['event_time'])
        result = self._call('decide', event, json_value(state))
        return read_decision(result).validate(self.spec,
            None if isinstance(self.spec, StrategySpecV2) else event['symbol'])

    def require_event_time(self, event_time):
        if self._model_effective_at is not None:
            require_model_effective(event_time, self._model_effective_at)

    def migrate_state(self, state, from_version):
        if self._closed:
            raise StrategyWorkerError('strategy loader is closed')
        if runtime_identity() != self.binding['runtime_sha256']:
            raise StrategyWorkerError('strategy runtime code identity changed')
        if not isinstance(self.spec, StrategySpecV2):
            raise ValueError('state migration requires V2')
        policy = self.spec.state
        if policy['migration'] == 'reset':
            return {}
        if policy['migration'] == 'preserve':
            if from_version != policy['version']:
                raise ValueError('preserve requires the same state schema')
            return json_value(state)
        if from_version not in policy['from_versions']:
            raise ValueError('source state schema not declared for migration')
        result = self._call('migrate', dict(from_version=from_version), json_value(state))
        if not isinstance(result, dict):
            raise ValueError('migrated state must be a JSON object')
        return json_value(result)


_PERSISTENT_LOCK = threading.Lock()
_PERSISTENT_SESSIONS: set['_PersistentWorkerSession'] = set()


def _shutdown_persistent_sessions():
    with _PERSISTENT_LOCK:
        sessions = list(_PERSISTENT_SESSIONS)
    for session in sessions:
        session.close(force=True)


atexit.register(_shutdown_persistent_sessions)


class _PersistentWorkerSession:
    """Isolated research-only persistent worker subprocess bound to one package."""

    def __init__(self, proc: subprocess.Popen, tempdir: tempfile.TemporaryDirectory):
        self.proc = proc
        self.tempdir = tempdir
        self._lock = threading.Lock()
        self._closed = False
        self._stderr_thread = threading.Thread(target=self._drain_stderr, name='factorlab-persistent-stderr', daemon=True)
        self._stderr_thread.start()
        with _PERSISTENT_LOCK:
            _PERSISTENT_SESSIONS.add(self)
        self._finalizer = weakref.finalize(self, _reap_persistent_session, proc, tempdir)

    def _drain_stderr(self):
        try:
            while self.proc.stderr is not None:
                chunk = self.proc.stderr.read(8192)
                if not chunk:
                    break
        except (OSError, ValueError):
            pass

    def exchange(self, payload_line: bytes, *, deadline: float) -> tuple[bytes, bool]:
        with self._lock:
            if self._closed or self.proc.poll() is not None:
                raise StrategyWorkerError('strategy worker failed (no decision committed)')
            result: list[bytes] = []
            oversized = False
            error_box: list[BaseException] = []

            def _roundtrip():
                nonlocal oversized
                try:
                    self.proc.stdin.write(payload_line)
                    self.proc.stdin.flush()
                    line = self.proc.stdout.readline(_MAX_RESPONSE_BYTES + 2)
                    if len(line) > _MAX_RESPONSE_BYTES + 1 or (line and not line.endswith(b'\n')):
                        oversized = True
                        return
                    result.append(line.rstrip(b'\r\n'))
                except BaseException as exc:
                    error_box.append(exc)

            worker_thread = threading.Thread(target=_roundtrip, name='factorlab-persistent-io', daemon=True)
            worker_thread.start()
            remaining = max(0.01, deadline - time.monotonic())
            worker_thread.join(timeout=remaining)
            if worker_thread.is_alive():
                # Terminate and reap child BEFORE joining IO threads and closing streams
                # so a blocked stdin.write() never deadlocks on buffered pipe locks.
                self.close(force=True, join_thread=worker_thread)
                raise StrategyWorkerError('strategy worker timed out')
            if error_box:
                self.close(force=True)
                raise StrategyWorkerError('strategy worker failed (no decision committed)') from error_box[0]
            if oversized:
                self.close(force=True)
                return b'', True
            return (result[0] if result else b''), False

    def close(self, *, force: bool = False, join_thread: threading.Thread | None = None):
        if self._closed:
            return
        self._closed = True
        with _PERSISTENT_LOCK:
            _PERSISTENT_SESSIONS.discard(self)
        if not force:
            try:
                if self.proc.stdin is not None and not self.proc.stdin.closed:
                    self.proc.stdin.close()
            except (OSError, ValueError):
                pass
            try:
                self.proc.wait(timeout=0.5)
            except (subprocess.TimeoutExpired, OSError):
                pass
        _terminate_and_reap(self.proc, close_streams=False)
        if join_thread is not None:
            join_thread.join(timeout=2.0)
        self._stderr_thread.join(timeout=2.0)
        _close_proc_streams(self.proc)
        try:
            self.tempdir.cleanup()
        except OSError:
            pass
        if self._finalizer.alive:
            self._finalizer.detach()


def _reap_persistent_session(proc: subprocess.Popen, tempdir: tempfile.TemporaryDirectory):
    _terminate_and_reap(proc)
    try:
        tempdir.cleanup()
    except OSError:
        pass


def _cleanup_slots(slots: set[_ExecutionSlot]):
    for slot in list(slots):
        slot.cancel_and_terminate()
