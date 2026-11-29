"""Thread-safe and OS-managed cross-process advisory file locking for local registries.

Locking Contract & Policy (ADR009 / REM03-A):
- Ownership: Exclusive lock per canonical lock-file path across both threads (in-process
  reference-counted ``threading.Lock``) and OS processes (Windows ``msvcrt.locking`` on
  byte range ``[0, 1)`` at offset 0; POSIX ``fcntl.flock``).
- Persistent Lock Files: Lock files are opened with ``O_CREAT | O_RDWR`` (never ``O_EXCL``)
  and are never unlinked on release. A lock file remaining on disk after abrupt process
  termination never indicates an active lock because the OS kernel releases the lock
  automatically when the owning process's file descriptors close.
- Reentrancy Policy: Explicitly NON-REENTRANT per canonical lock path. Re-acquiring a
  lock path already held by the current thread fails fast with ``LockReentrancyError``
  (a ``RuntimeError`` subclass) rather than deadlocking.
- Lock Ordering: Callers acquiring multiple distinct locks must obey the documented
  outer-to-inner hierarchy (e.g., ``scope_family_lock`` -> ``scope_lock``;
  ``evaluation_factory_lock`` -> ``usage_scope_lock``) to prevent deadlocks.
- Timeout Semantics: Monotonic deadline (``time.monotonic()``) governs both in-process
  thread lock acquisition and OS file lock contention polling. Expected OS lock contention
  retries until timeout; unexpected I/O errors propagate immediately.
- Thread Lock Cache Cleanup: Reference-counted per canonical path; entries are removed
  when ``refcount`` drops to 0 and are never evicted while another thread holds or waits
  for the same lock.
"""

from __future__ import annotations

import errno
import os
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

if sys.platform == "win32":
    import msvcrt
else:  # pragma: no cover - exercised on POSIX/Linux platforms
    import fcntl


class LockReentrancyError(RuntimeError):
    """Raised when a thread attempts nested acquisition of a lock path it already holds."""


@dataclass(slots=True)
class _ThreadLockEntry:
    lock: threading.Lock
    refcount: int = 0


_THREAD_LOCKS_GUARD = threading.Lock()
_THREAD_LOCKS: dict[Path, _ThreadLockEntry] = {}
_HELD_LOCKS = threading.local()

_WINDOWS_CONTENTION_WINERRORS = frozenset({33, 36})  # ERROR_LOCK_VIOLATION, ERROR_SHARING_BUFFER
_WINDOWS_CONTENTION_ERRNOS = frozenset({errno.EACCES, errno.EAGAIN, errno.EDEADLK})
_POSIX_CONTENTION_ERRNOS = frozenset({errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK})


def _canonical_lock_path(lock_path: Path) -> Path:
    return Path(os.path.normcase(os.path.abspath(lock_path)))


def _held_set() -> set[Path]:
    held = getattr(_HELD_LOCKS, "paths", None)
    if held is None:
        held = set()
        _HELD_LOCKS.paths = held
    return held


def active_thread_lock_count() -> int:
    """Return the current number of active/waiting entries in the thread lock table."""
    with _THREAD_LOCKS_GUARD:
        return len(_THREAD_LOCKS)


def _acquire_thread_lock_entry(resolved: Path) -> _ThreadLockEntry:
    with _THREAD_LOCKS_GUARD:
        entry = _THREAD_LOCKS.get(resolved)
        if entry is None:
            entry = _ThreadLockEntry(lock=threading.Lock(), refcount=0)
            _THREAD_LOCKS[resolved] = entry
        entry.refcount += 1
        return entry


def _release_thread_lock_entry(resolved: Path, entry: _ThreadLockEntry) -> None:
    with _THREAD_LOCKS_GUARD:
        entry.refcount -= 1
        if entry.refcount == 0 and _THREAD_LOCKS.get(resolved) is entry:
            del _THREAD_LOCKS[resolved]


def _is_expected_os_contention(exc: OSError) -> bool:
    if isinstance(exc, BlockingIOError):
        return True
    if sys.platform == "win32":
        if getattr(exc, "winerror", None) in _WINDOWS_CONTENTION_WINERRORS:
            return True
        if exc.errno in _WINDOWS_CONTENTION_ERRNOS:
            return True
        return False
    return exc.errno in _POSIX_CONTENTION_ERRNOS  # pragma: no cover


def _try_acquire_os_lock(fd: int) -> None:
    if sys.platform == "win32":
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    else:  # pragma: no cover - exercised on POSIX/Linux platforms
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _release_os_lock(fd: int) -> None:
    if sys.platform == "win32":
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:  # pragma: no cover - exercised on POSIX/Linux platforms
        fcntl.flock(fd, fcntl.LOCK_UN)


@contextmanager
def locked_path(
    lock_path: Path,
    *,
    timeout_seconds: float = 15.0,
    poll_interval: float = 0.005,
) -> Iterator[None]:
    """Acquire an in-process thread lock and an OS-managed inter-process file lock."""
    if isinstance(timeout_seconds, bool) or timeout_seconds < 0:
        raise ValueError("timeout_seconds must be a non-negative number.")
    if isinstance(poll_interval, bool) or poll_interval <= 0:
        raise ValueError("poll_interval must be a positive number.")

    resolved = _canonical_lock_path(lock_path)
    held = _held_set()
    if resolved in held:
        raise LockReentrancyError(
            f"REENTRANT_LOCK_PROHIBITED: Lock '{resolved.name}' is already held by this thread."
        )

    deadline = time.monotonic() + timeout_seconds
    entry = _acquire_thread_lock_entry(resolved)
    thread_acquired = False

    try:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            thread_acquired = entry.lock.acquire(blocking=False)
        else:
            thread_acquired = entry.lock.acquire(timeout=remaining)
        if not thread_acquired:
            raise TimeoutError(
                f"Timed out after {timeout_seconds:.3f}s waiting for lock '{resolved.name}'."
            )

        held.add(resolved)
        fd: int | None = None
        os_locked = False
        try:
            try:
                fd = os.open(str(resolved), os.O_CREAT | os.O_RDWR, 0o600)
            except FileNotFoundError:
                resolved.parent.mkdir(parents=True, exist_ok=True)
                fd = os.open(str(resolved), os.O_CREAT | os.O_RDWR, 0o600)
            while True:
                try:
                    _try_acquire_os_lock(fd)
                    os_locked = True
                    break
                except OSError as exc:
                    if not _is_expected_os_contention(exc):
                        raise
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError(
                            f"Timed out after {timeout_seconds:.3f}s waiting for lock "
                            f"'{resolved.name}'."
                        ) from None
                    time.sleep(min(poll_interval, max(0.001, remaining)))

            yield
        finally:
            try:
                if os_locked and fd is not None:
                    try:
                        _release_os_lock(fd)
                    except OSError:
                        pass
            finally:
                if fd is not None:
                    os.close(fd)
                held.discard(resolved)
    finally:
        if thread_acquired:
            entry.lock.release()
        _release_thread_lock_entry(resolved, entry)


__all__ = [
    "LockReentrancyError",
    "active_thread_lock_count",
    "locked_path",
]
