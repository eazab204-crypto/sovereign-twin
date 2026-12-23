"""What this layer is allowed to spend on a machine that also does other work.

The owner's laptop is an i7-8665U with 16 GB: eight logical cores and enough memory for
an editor, a browser and the work he is actually doing. A layer that starts a thread per
driver call, keeps every abandoned thread's ledger entry forever, or reserves buffers
until the machine swaps is a layer that takes the machine away from him. So the budget is
explicit, and going over it is a refusal with the numbers in it rather than an
``OSError`` or a swap storm somewhere else.

Three bounds, and each has the same shape: count it, refuse over the ceiling, say what
the ceiling was.

* **Threads.** Driver calls and automation work run on threads this layer starts. The
  budget is a count, and a caller that would exceed it is refused rather than queued
  behind work that may never finish.
* **Memory.** Buffers the layer sizes itself - screenshots, evidence, a file it reads
  whole - reserve their size before they allocate. A reservation over the ceiling is
  refused, so the failure is a refusal in the receipt instead of a process killed by the
  operating system.
* **Ledgers.** Anything the layer keeps "for the record" is bounded: a long session must
  not turn its own history into a leak.

The numbers come from configuration (`HOST_MAX_THREADS`, `HOST_MEMORY_CEILING_MB`) and
default to something a 16 GB machine can carry alongside its owner's work.
"""
from __future__ import annotations

import threading
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Deque, Dict, Iterator, List, Optional
from collections import deque

from core.host.errors import HostUnavailable, InvalidArgument

#: Threads this layer may have live at once. Eight logical cores; a host layer that needs
#: more than four per core at once is doing something other than driving a desktop.
DEFAULT_MAX_THREADS = 32
#: Bytes this layer may have reserved at once. Half a gigabyte is several full-screen
#: captures plus a document; anything larger is a job for a stream, not a buffer.
DEFAULT_MEMORY_CEILING = 512 * 1024 * 1024
#: How many entries a ledger keeps. Old entries are dropped, and `usage()` says how many
#: were dropped so a reader is never told the list is complete when it is not.
DEFAULT_LEDGER_SIZE = 64


@dataclass(frozen=True)
class Budget:
    """The ceilings, as numbers, so a refusal can quote them."""

    max_threads: int = DEFAULT_MAX_THREADS
    memory_ceiling_bytes: int = DEFAULT_MEMORY_CEILING
    ledger_size: int = DEFAULT_LEDGER_SIZE

    def __post_init__(self) -> None:
        if int(self.max_threads) < 1:
            raise InvalidArgument(f"max_threads has to be at least 1, not {self.max_threads}")
        if int(self.memory_ceiling_bytes) < 1024 * 1024:
            raise InvalidArgument(
                "memory_ceiling_bytes has to be at least a megabyte, not "
                f"{self.memory_ceiling_bytes}")
        if int(self.ledger_size) < 1:
            raise InvalidArgument(f"ledger_size has to be at least 1, not {self.ledger_size}")

    def as_dict(self) -> Dict[str, Any]:
        return {"max_threads": int(self.max_threads),
                "memory_ceiling_bytes": int(self.memory_ceiling_bytes),
                "ledger_size": int(self.ledger_size)}


def budget_from_settings(settings: Any) -> Budget:
    """The configured budget, or the defaults a 16 GB laptop can carry."""
    threads = getattr(settings, "host_max_threads", None)
    memory_mb = getattr(settings, "host_memory_ceiling_mb", None)
    ledger = getattr(settings, "host_ledger_size", None)
    return Budget(
        max_threads=int(threads) if threads not in (None, "") else DEFAULT_MAX_THREADS,
        memory_ceiling_bytes=(int(memory_mb) * 1024 * 1024) if memory_mb not in (None, "")
        else DEFAULT_MEMORY_CEILING,
        ledger_size=int(ledger) if ledger not in (None, "") else DEFAULT_LEDGER_SIZE,
    )


class BoundedLedger:
    """A list that keeps its newest ``size`` entries and counts what it dropped.

    Used for anything kept for the record - abandoned workers, abandoned calls, refusals
    a caller may want to read - so a session that runs for a week does not grow a list
    that nobody ever trims. `dropped` is the honest half: a reader can tell "these are all
    of them" from "these are the last sixty-four".
    """

    def __init__(self, size: int = DEFAULT_LEDGER_SIZE) -> None:
        self._entries: Deque[Dict[str, Any]] = deque(maxlen=max(1, int(size)))
        self._dropped = 0
        self._lock = threading.Lock()

    def add(self, entry: Dict[str, Any]) -> None:
        with self._lock:
            if len(self._entries) == self._entries.maxlen:
                self._dropped += 1
            self._entries.append(dict(entry))

    def entries(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(entry) for entry in self._entries]

    @property
    def dropped(self) -> int:
        with self._lock:
            return int(self._dropped)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._dropped = 0


class ResourceGuard:
    """The live accounting for one host agent: threads, memory, and what is refused.

    Deliberately not a global: two agents in one process (a test and a product path, two
    backends) each get their own budget, so one cannot starve the other's accounting.
    """

    def __init__(self, budget: Optional[Budget] = None) -> None:
        self.budget = budget or Budget()
        self._threads = threading.BoundedSemaphore(int(self.budget.max_threads))
        self._live_threads = 0
        self._reserved = 0
        self._lock = threading.Lock()
        self._refusals = BoundedLedger(self.budget.ledger_size)

    # ------------------------------------------------------------- threads
    def acquire_thread(self, *, what: str = "a driver call") -> None:
        """Take one thread slot, or refuse and say what the budget was.

        Refusing rather than blocking is the point: a slot is held for the life of a
        thread that may be stuck in a Win32 call, so waiting for one is waiting for a
        hang to clear. The slot is released by the thread that took it, when that thread
        ends - which is why this is a pair of calls and not only a context manager: a
        thread that outlives its caller still holds its slot, and that is the truth.
        """
        if not self._threads.acquire(blocking=False):
            self._refuse("threads", what,
                         f"all {self.budget.max_threads} thread slots are in use")
            raise HostUnavailable(
                f"{what} needs a thread and all {self.budget.max_threads} slots are in "
                "use; nothing was started")
        with self._lock:
            self._live_threads += 1

    def release_thread(self) -> None:
        with self._lock:
            self._live_threads = max(0, self._live_threads - 1)
        try:
            self._threads.release()
        except ValueError:  # pragma: no cover - more releases than acquires is a bug
            pass

    @contextmanager
    def thread_slot(self, *, what: str = "a driver call") -> Iterator[None]:
        """A slot for the length of the block, for work that ends with the block."""
        self.acquire_thread(what=what)
        try:
            yield
        finally:
            self.release_thread()

    # -------------------------------------------------------------- memory
    @contextmanager
    def reserve(self, nbytes: int, *, what: str = "a buffer") -> Iterator[int]:
        """Reserve `nbytes` against the ceiling, or refuse before allocating anything."""
        size = int(nbytes)
        if size < 0:
            raise InvalidArgument(f"a reservation cannot be negative, not {size}")
        with self._lock:
            if self._reserved + size > int(self.budget.memory_ceiling_bytes):
                over = self._reserved + size
            else:
                over = None
                self._reserved += size
        if over is not None:
            self._refuse("memory", what,
                         f"{over} bytes would exceed the ceiling of "
                         f"{self.budget.memory_ceiling_bytes}")
            raise HostUnavailable(
                f"{what} asked for {size} bytes and {self._reserved} are already "
                f"reserved, which would exceed the ceiling of "
                f"{self.budget.memory_ceiling_bytes} bytes; nothing was allocated")
        try:
            yield size
        finally:
            with self._lock:
                self._reserved -= size

    # --------------------------------------------------------------- state
    def _refuse(self, kind: str, what: str, detail: str) -> None:
        self._refusals.add({"kind": kind, "what": str(what), "detail": str(detail)})

    def refusals(self) -> List[Dict[str, Any]]:
        return self._refusals.entries()

    def usage(self) -> Dict[str, Any]:
        with self._lock:
            return {"threads_live": int(self._live_threads),
                    "threads_free": int(self._threads._value),  # noqa: SLF001 - the count is the report
                    "memory_reserved_bytes": int(self._reserved),
                    "budget": self.budget.as_dict(),
                    "refusals": len(self._refusals.entries()),
                    "refusals_dropped": self._refusals.dropped}
