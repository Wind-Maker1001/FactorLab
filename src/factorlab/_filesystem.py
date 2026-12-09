"""Stable identity for path/handle comparisons across supported CPython builds."""
import json
import math
import os
from pathlib import Path
import tempfile
from threading import Lock
from time import time


def save(path, value):
    """Atomically publish strict, indented UTF-8 JSON through a sibling .tmp file."""
    path = Path(path)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    temporary.replace(path)


def stat_identity(info):
    timestamp = (getattr(info, 'st_birthtime_ns', info.st_ctime_ns)
                 if os.name == 'nt' else info.st_ctime_ns)
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, timestamp)


def _safe_float(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _atomic_write_lines(path: Path, lines: list[bytes]) -> None:
    path = Path(os.path.abspath(path))
    descriptor, temporary = tempfile.mkstemp(prefix='.' + path.name + '-', dir=path.parent)
    temp_path = Path(temporary)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            for line in lines:
                stream.write(line)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_path, path)
    finally:
        temp_path.unlink(missing_ok=True)


_WORKER_RECEIPT_LOCK = Lock()


def record_worker_receipt(monitor_dir, receipt):
    """Serialize bounded operational receipts across host threads and processes."""
    directory = Path(os.path.abspath(monitor_dir))
    for part in (directory, *directory.parents):
        if part.is_symlink():
            raise ValueError(f'receipt directory cannot traverse symlinks: {part}')
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    with _WORKER_RECEIPT_LOCK:
        fd = os.open(directory / 'worker-receipts.lock', os.O_RDWR | os.O_CREAT, 0o600)
        with os.fdopen(fd, 'r+b', buffering=0) as handle:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                return append_bounded_jsonl(directory / 'worker-receipts.jsonl', receipt,
                    max_bytes=8 * 1024 * 1024, retention_seconds=8 * 86400,
                    now=receipt['observed_at'])
            finally:
                handle.seek(0)
                if os.name == 'nt':
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def append_bounded_jsonl(
    path: Path,
    record: dict,
    *,
    max_bytes: int,
    retention_seconds: int,
    timestamp_key: str = 'observed_at',
    now: float | None = None,
) -> dict:
    """Append a JSONL record and enforce time-based retention + strict byte cap."""
    now_ts = float(time() if now is None else now)
    encoded = (json.dumps(record, allow_nan=False, sort_keys=True, separators=(',', ':'), default=str) + '\n').encode('utf-8')
    if len(encoded) > max_bytes:
        raise ValueError(f'JSONL record exceeds byte budget: {len(encoded)} > {max_bytes}')
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)

    # Append directly while both byte and age limits permit it.
    needs_compact = not path.exists() or (path.stat().st_size + len(encoded) > max_bytes)
    cutoff = now_ts - retention_seconds
    if not needs_compact:
        try:
            with path.open('rb') as stream:
                first_line = stream.readline()
            if first_line:
                first_obj = json.loads(first_line.decode('utf-8', errors='replace'))
                first_ts = _safe_float(first_obj.get(timestamp_key))
                if first_ts is not None and first_ts < cutoff:
                    needs_compact = True
        except (OSError, ValueError):
            needs_compact = True

    if not needs_compact:
        flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT
        fd = os.open(path, flags, 0o600)
        with os.fdopen(fd, 'ab') as stream:
            stream.write(encoded)
            stream.flush()
        return dict(compacted=False, size_bytes=path.stat().st_size)

    kept: list[bytes] = []
    if path.exists():
        with path.open('rb') as stream:
            for raw in stream:
                stripped = raw.strip()
                if not stripped:
                    continue
                try:
                    obj = json.loads(stripped.decode('utf-8', errors='replace'))
                except ValueError:
                    continue
                ts = _safe_float(obj.get(timestamp_key))
                if ts is not None and ts < cutoff:
                    continue
                kept.append(stripped + b'\n')
    kept.append(encoded)

    # Enforce strict byte ceiling by dropping oldest lines first.
    total = sum(len(line) for line in kept)
    # Reclaim headroom only after reaching the cap, amortizing subsequent appends.
    target_bytes = max(len(encoded), max_bytes * 9 // 10) if total > max_bytes else max_bytes
    start_idx = 0
    while total > target_bytes and start_idx < len(kept) - 1:
        total -= len(kept[start_idx])
        start_idx += 1
    kept = kept[start_idx:]
    _atomic_write_lines(path, kept)
    return dict(compacted=True, retained_records=len(kept), size_bytes=sum(len(line) for line in kept))


