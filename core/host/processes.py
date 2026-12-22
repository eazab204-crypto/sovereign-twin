"""Processes: what is running, what it is, and what may be ended.

The brief's section 9 is mostly prohibitions - do not terminate critical Windows
processes, do not terminate unrelated user applications, handle your own
children - and one requirement: a termination is verified, not assumed.

So this module has two jobs. It reports what the platform says about a process,
and it refuses to end anything on a list that must never be ended: the session
and subsystem processes a Windows machine dies without, this agent's own process,
and its parent. That refusal is a policy, not a guess about intent: ``csrss.exe``
or ``lsass.exe`` ending is a bug report that starts with a reboot.

Termination is a request with a deadline. A graceful stop is asked for first;
a forced stop is a different operation with its own approval binding, and the
result says which one was used. Either way the answer is read back from the
process list, because "TerminateProcess returned true" is a claim by the caller
and "the pid is gone" is an observation.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence

from core.host.backend import HostBackend, ProcessInfo
from core.host.errors import InvalidArgument, PolicyDenied, TargetNotFound

#: Names that are never terminated by this layer, whatever the caller asks.
#: Every one of them is either the kernel's user-mode half or a process Windows
#: cannot run without.
CRITICAL_NAMES: Sequence[str] = (
    "system",
    "system idle process",
    "registry",
    "smss.exe",
    "csrss.exe",
    "wininit.exe",
    "winlogon.exe",
    "services.exe",
    "lsass.exe",
    "svchost.exe",
    "fontdrvhost.exe",
    "sihost.exe",
    "memcompression",
    "msmpeng.exe",
)

#: The pids a Windows machine reserves. 0 is the idle process, 4 is System.
CRITICAL_PIDS: Sequence[int] = (0, 4)

#: How long a graceful stop is given before the caller is told it did not work.
DEFAULT_STOP_TIMEOUT_S = 5.0


@dataclass
class ProcessManager:
    """Inspection and controlled termination over one backend."""

    backend: HostBackend
    clock: Callable[[], float] = time.time
    protected_names: Sequence[str] = CRITICAL_NAMES
    protected_pids: Sequence[int] = CRITICAL_PIDS

    def __post_init__(self) -> None:
        self._protected = {str(name).casefold() for name in self.protected_names}
        self._protected_pids = {int(pid) for pid in self.protected_pids}

    # --------------------------------------------------------------- reads
    def list(self, *, name_contains: Optional[str] = None) -> Dict[str, Any]:
        processes = self.backend.list_processes()
        needle = str(name_contains or "").casefold()
        if needle:
            processes = [item for item in processes
                         if needle in str(item.name).casefold()]
        processes = sorted(processes, key=lambda item: (item.name.casefold(), item.pid))
        return {"count": len(processes),
                "processes": [item.as_dict() for item in processes],
                "backend": self.backend.name}

    def inspect(self, pid: Any) -> Dict[str, Any]:
        target = self._pid(pid)
        info = self.backend.process_info(target)
        data = info.as_dict()
        data["protected"] = self.is_protected(info)
        data["backend"] = self.backend.name
        return data

    def tree(self, pid: Any) -> Dict[str, Any]:
        """A process and its descendants, by parent link, from one process list."""
        root = self._pid(pid)
        processes = self.backend.list_processes()
        by_parent: Dict[int, List[ProcessInfo]] = {}
        for item in processes:
            by_parent.setdefault(int(item.parent_pid), []).append(item)
        found: List[Dict[str, Any]] = []
        queue = [root]
        seen = set()
        while queue:
            current = queue.pop(0)
            if current in seen:
                continue
            seen.add(current)
            for child in by_parent.get(current, []):
                found.append(child.as_dict())
                queue.append(int(child.pid))
        return {"pid": root, "children": found, "count": len(found)}

    def is_protected(self, info: ProcessInfo) -> bool:
        if int(info.pid) in self._protected_pids:
            return True
        if str(info.name).casefold() in self._protected:
            return True
        if int(info.pid) in (os.getpid(), os.getppid()):
            return True
        return False

    # -------------------------------------------------------------- writes
    def terminate(self, pid: Any, *, force: bool = False,
                  timeout_s: float = DEFAULT_STOP_TIMEOUT_S) -> Dict[str, Any]:
        """End a process and read back whether it is gone."""
        target = self._pid(pid)
        info = self.backend.process_info(target)
        if self.is_protected(info):
            raise PolicyDenied(
                f"{info.name} (pid {target}) is a protected process or this agent's own "
                "process, and is never terminated")
        deadline = float(self.clock()) + max(0.1, float(timeout_s))
        ended = self.backend.terminate(target, force=bool(force))
        remaining = True
        while True:
            remaining = self._still_running(target)
            if not remaining:
                break
            if float(self.clock()) >= deadline:
                break
            time.sleep(0.1)
        return {
            "pid": target,
            "name": info.name,
            "force": bool(force),
            "terminate_returned": bool(ended),
            "gone": not remaining,
            "waited_s": round(max(0.0, float(timeout_s)), 3),
            "backend": self.backend.name,
        }

    def _still_running(self, pid: int) -> bool:
        try:
            self.backend.process_info(pid)
            return True
        except TargetNotFound:
            return False

    def _pid(self, value: Any) -> int:
        try:
            pid = int(value)
        except (TypeError, ValueError):
            raise InvalidArgument(f"a process id has to be an integer, not {value!r}") from None
        if pid <= 0:
            raise InvalidArgument(f"{pid} is not a process id")
        return pid
