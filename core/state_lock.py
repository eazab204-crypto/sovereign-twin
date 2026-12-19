"""One writer per state directory, with the mechanism behind a seam.

Two processes opening the same state directory can both read a saga, both write
it, and leave the second write describing a state the first never saw. The
answer is an exclusive lock held for as long as the state is open.

The mechanism is a seam for two reasons. A platform without ``fcntl`` has no
advisory file lock, and the fallback there is an in-process lock that says so
rather than pretending to be cross-process. And a test needs to prove that the
lock is taken and released without depending on the host's locking at all, which
is what ``backend`` is for.

What this is not: it is not a distributed lock, it does not survive a machine
that keeps the file handle open after the process dies in a way the OS does not
clean up, and it says which of those it is through ``shared_across_processes``.
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Any, Optional

try:  # POSIX
    import fcntl as _fcntl
except ImportError:  # pragma: no cover - Windows and anything without fcntl
    _fcntl = None

try:  # Windows
    import msvcrt as _msvcrt
except ImportError:
    _msvcrt = None


class StateLockError(RuntimeError):
    """The state directory could not be locked, so nothing may write to it."""


class ProcessBackend:
    """The host's own file lock: ``flock`` on POSIX, ``msvcrt`` on Windows."""

    shared_across_processes = True

    def acquire(self, handle: Any, *, blocking: bool) -> bool:
        if _fcntl is not None:
            flags = _fcntl.LOCK_EX | (0 if blocking else _fcntl.LOCK_NB)
            try:
                _fcntl.flock(handle.fileno(), flags)
            except OSError:
                return False
            return True
        if _msvcrt is not None:  # pragma: no cover - Windows only
            try:
                _msvcrt.locking(handle.fileno(), _msvcrt.LK_NBLCK, 1)
            except OSError:
                return False
            return True
        return False

    def release(self, handle: Any) -> None:
        if _fcntl is not None:
            try:
                _fcntl.flock(handle.fileno(), _fcntl.LOCK_UN)
            except OSError:
                pass
        elif _msvcrt is not None:  # pragma: no cover - Windows only
            try:
                _msvcrt.locking(handle.fileno(), _msvcrt.LK_UNLCK, 1)
            except OSError:
                pass


class InProcessBackend:
    """The fallback: one lock per path inside this process, and it says so.

    A platform without a file lock gets correctness inside one process and an
    honest answer about the rest: ``shared_across_processes`` is false, so a
    caller that needs more can refuse instead of assuming.
    """

    shared_across_processes = False
    _locks: dict = {}
    _guard = threading.Lock()

    def _lock_for(self, key: str) -> Any:
        with InProcessBackend._guard:
            lock = InProcessBackend._locks.get(key)
            if lock is None:
                lock = threading.Lock()
                InProcessBackend._locks[key] = lock
            return lock

    def acquire(self, handle: Any, *, blocking: bool) -> bool:
        lock = self._lock_for(str(getattr(handle, "name", "")))
        if blocking:
            return lock.acquire(timeout=5.0)
        return lock.acquire(blocking=False)

    def release(self, handle: Any) -> None:
        lock = self._lock_for(str(getattr(handle, "name", "")))
        if lock.locked():
            try:
                lock.release()
            except RuntimeError:  # pragma: no cover - released by another thread
                pass


class StateLock:
    """An exclusive lock on one state directory, held until it is released."""

    def __init__(self, directory: Any, *, timeout: float = 5.0,
                 backend: Optional[Any] = None, poll: float = 0.05) -> None:
        self.directory = Path(directory)
        self.path = self.directory / ".state.lock"
        self.timeout = float(timeout)
        self.poll = float(poll)
        chosen = backend if backend is not None else ProcessBackend()
        self.backend = chosen
        self._handle: Optional[Any] = None
        self._held = False

    @property
    def shared_across_processes(self) -> bool:
        return bool(getattr(self.backend, "shared_across_processes", False))

    @property
    def held(self) -> bool:
        return self._held

    def acquire(self) -> "StateLock":
        if self._held:
            return self
        self.directory.mkdir(parents=True, exist_ok=True)
        handle = open(self.path, "a+")
        deadline = time.monotonic() + self.timeout
        while True:
            if self.backend.acquire(handle, blocking=False):
                self._handle = handle
                self._held = True
                return self
            if time.monotonic() >= deadline:
                handle.close()
                raise StateLockError(
                    f"{self.directory} is locked by another writer; refusing to open it "
                    f"after {self.timeout:.1f}s")
            time.sleep(self.poll)

    def release(self) -> None:
        if not self._held or self._handle is None:
            return
        try:
            self.backend.release(self._handle)
        finally:
            self._handle.close()
            self._handle = None
            self._held = False

    def __enter__(self) -> "StateLock":
        return self.acquire()

    def __exit__(self, *exc: Any) -> None:
        self.release()


def available_backend() -> Any:
    """The best backend this platform has, and never one that lies about it."""
    if _fcntl is not None or _msvcrt is not None:
        return ProcessBackend()
    return InProcessBackend()
