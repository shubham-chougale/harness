"""Atomic, lock-guarded writes for state files (stdlib only)."""

from __future__ import annotations

import contextlib
import logging
import os
import tempfile
import time
import uuid
from collections.abc import Iterator
from pathlib import Path

log = logging.getLogger(__name__)

LOCK_TIMEOUT_S = 10.0
LOCK_STALE_S = 30.0
STALE_ENV = "HARNESS_LOCK_STALE_S"
_POLL_S = 0.02


class StateLockTimeout(TimeoutError):
    """Raised when a state file lock cannot be acquired in time."""


def _lock_path(path: Path) -> Path:
    return path.with_name(path.name + ".lock")


def stale_threshold(stale_after: float | None = None) -> float:
    """Seconds after which a lockfile is abandoned: argument, else HARNESS_LOCK_STALE_S."""
    if stale_after is not None:
        return stale_after
    try:
        return float(os.environ.get(STALE_ENV, LOCK_STALE_S))
    except ValueError:
        return LOCK_STALE_S


def _read_token(lock: Path) -> str | None:
    try:
        return lock.read_text(encoding="utf-8")
    except OSError:
        return None


def _unlink_lock(lock: Path) -> None:
    """Unlink `lock`, retrying briefly: on Windows a file another thread has open
    (e.g. being read for its token) refuses deletion with PermissionError."""
    for _ in range(50):
        try:
            lock.unlink()
            return
        except FileNotFoundError:
            return
        except PermissionError:
            time.sleep(_POLL_S)
    lock.unlink()


def _break_if_stale(lock: Path, stale_after: float) -> None:
    """Remove `lock` only if it is old AND still holds the token we inspected.

    Every acquisition writes a unique pid:nonce token, so a lock re-created by
    another process between our age check and the unlink carries a different token
    and is left alone. (A sub-millisecond window between the final re-read and
    the unlink remains; closing it fully needs OS-level locks.)
    """
    try:
        age = time.time() - lock.stat().st_mtime
    except FileNotFoundError:
        return
    if age <= stale_after:
        return
    inspected = _read_token(lock)
    if inspected is None or _read_token(lock) != inspected:
        return
    log.warning("state_lock.stale_removed path=%s age=%.1f", lock, age)
    _unlink_lock(lock)


def _acquire(lock: Path, deadline: float, stale_after: float) -> str:
    """Create the lockfile exclusively; returns our unique token."""
    token = f"{os.getpid()}:{uuid.uuid4().hex}"
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except (FileExistsError, PermissionError):  # PermissionError: Windows, lock mid-delete
            _break_if_stale(lock, stale_after)
            if time.monotonic() >= deadline:
                raise StateLockTimeout(f"Could not acquire lock {lock}") from None
            time.sleep(_POLL_S)
    try:
        os.write(fd, token.encode())
    except BaseException:
        os.close(fd)
        _unlink_lock(lock)  # we just created it and hold no token: remove our own file
        raise
    os.close(fd)
    return token


@contextlib.contextmanager
def file_lock(
    path: Path, timeout: float = LOCK_TIMEOUT_S, stale_after: float | None = None
) -> Iterator[None]:
    """Exclusive inter-process lock for `path` via an O_EXCL lockfile.

    A lockfile older than `stale_after` seconds (default: HARNESS_LOCK_STALE_S or
    30s) is treated as abandoned. On exit only our own lockfile (matching token) is
    removed. Not re-entrant: do not nest on the same path.
    """
    lock = _lock_path(path)
    lock.parent.mkdir(parents=True, exist_ok=True)
    token = _acquire(lock, time.monotonic() + timeout, stale_threshold(stale_after))
    try:
        yield
    finally:
        if _read_token(lock) == token:
            _unlink_lock(lock)


def atomic_write_text(path: Path, text: str) -> None:
    """Write `text` to `path` atomically (temp file, fsync, os.replace)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp_name)
        raise


def locked_atomic_write(path: Path, text: str) -> None:
    """Acquire the state lock and atomically write `text`."""
    with file_lock(path):
        atomic_write_text(path, text)
