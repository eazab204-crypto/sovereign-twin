"""Running a child process, guarded the same way wherever it is done.

Two callers need the same three guards: the code sandbox, which runs untrusted
Python in a folder of its own, and the workforce runner, which runs a project's
own test command inside the project. Written twice, one copy drifts, and the
copy nobody tests is the one that is wrong when it matters.

What is here is only what both need and neither should re-derive:

* a scrubbed environment - the child gets the variables Python needs and none
  that look like a credential;
* a resource cap - memory, CPU time and file size, clamped to what the platform
  already allows, and skipped where the platform has no such limit;
* a way to end the whole tree, not just the process that was started, because a
  test runner starts children of its own and a timeout that leaves them running
  is not a timeout;
* a cap on captured output, so a noisy child cannot exhaust the caller's memory.
"""
from __future__ import annotations

import asyncio
import os
import subprocess
from typing import Any, Callable, Dict, Optional

try:  # POSIX only; the guardrails degrade to "timeout only" elsewhere.
    import resource
except ImportError:  # pragma: no cover - Windows
    resource = None  # type: ignore[assignment]

#: Substrings that mark an environment variable as secret; such variables are
#: stripped before the child process starts.
SECRET_MARKERS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "PASSWD", "CREDENTIAL")

#: Variables the child genuinely needs to run Python sanely.
ENV_ALLOWLIST = (
    "PATH",
    "HOME",
    "LANG",
    "LC_ALL",
    "TMPDIR",
    "TEMP",
    "TMP",
    "SYSTEMROOT",
    "PYTHONIOENCODING",
    "PYTHONPATH",
)


def on_windows() -> bool:
    """One seam for the platform question, so a test can answer it both ways."""
    return os.name == "nt"


def child_env() -> Dict[str, str]:
    """The environment a child gets: what it needs, and nothing that looks secret."""
    env: Dict[str, str] = {}
    for key in ENV_ALLOWLIST:
        value = os.environ.get(key)
        if value is not None:
            env[key] = value
    env.setdefault("PATH", os.defpath)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    # Belt and braces: drop anything that still looks like a secret.
    for key in list(env):
        if any(marker in key.upper() for marker in SECRET_MARKERS):
            env.pop(key, None)
    return env


def truncate(text: str, cap: int, stream: str = "output") -> str:
    """Cap captured output so a noisy child cannot exhaust the caller.

    The marker says how much was dropped rather than only that something was:
    "truncated" with no number reads like the end of the output, and a caller
    that believes it has the whole log will misread the failure.
    """
    cap = int(cap)
    if cap <= 0 or len(text) <= cap:
        return text
    dropped = len(text) - cap
    return text[:cap] + f"\n[proc] {stream} truncated: {dropped} more characters dropped"


#: "The caller did not say", which is different from "the caller says there is no
#: resource module here". A plain None default would make the second unsayable.
_UNSET: Any = object()


def resource_limits(memory_mb: int = 512, cpu_seconds: int = 60,
                    max_file_mb: int = 64, *,
                    resource_module: Any = _UNSET) -> Optional[Callable[[], None]]:
    """The ``preexec_fn`` that caps a child's resources, or None where there are none.

    Runs in the child between fork and exec, so it can only use
    async-signal-safe work: ``os`` and ``resource`` calls. Every limit is clamped
    to the current hard limit, and a limit the platform refuses is skipped rather
    than killing the run.
    """
    # The module is a seam, not a constant: the sandbox's own tests replace it to
    # ask what happens on a platform with no resource limits, and a second copy of
    # the check here would ignore them.
    limits = resource if resource_module is _UNSET else resource_module
    if limits is None:  # pragma: no cover - Windows
        return None

    memory_bytes = int(memory_mb) * 1024 * 1024
    file_bytes = int(max_file_mb) * 1024 * 1024
    cpu_soft = max(1, int(cpu_seconds))
    wanted = (
        (limits.RLIMIT_AS, (memory_bytes, memory_bytes)),
        (limits.RLIMIT_DATA, (memory_bytes, memory_bytes)),
        (limits.RLIMIT_CPU, (cpu_soft, cpu_soft + 2)),
        (limits.RLIMIT_FSIZE, (file_bytes, file_bytes)),
        (limits.RLIMIT_CORE, (0, 0)),
    )

    def _apply() -> None:
        # Own process group, so a timeout can take the whole tree down.
        try:
            os.setsid()
        except OSError:
            pass
        for what, (soft, hard) in wanted:
            try:
                _, current_hard = limits.getrlimit(what)
                if current_hard != resource.RLIM_INFINITY:
                    soft = min(soft, current_hard)
                    hard = min(hard, current_hard)
                limits.setrlimit(what, (soft, hard))
            except (ValueError, OSError):
                continue

    return _apply


async def terminate_tree(process: Any, *, platform: Optional[Callable[[], bool]] = None) -> str:
    """End the child and what it started, on the platform we are actually on.

    POSIX: the child runs in its own process group (``os.setsid`` in the
    pre-exec hook), so one ``killpg`` takes the group down. Windows: there is no
    ``killpg`` and no ``getpgid`` - calling them raised ``AttributeError`` out of
    the timeout handler and left the child running - so the tree is ended with
    ``taskkill /T``, which walks the parent/child links at the moment it runs.
    That walk is not a job object: a grandchild that re-parents before the walk,
    or one that detaches into its own session, can survive it. The direct child
    is always killed as well, and its exit is awaited, so nothing here returns
    while the process we started is alive.
    """
    import signal

    method = "none"
    # Same seam as the resource module: the caller's platform answer decides, so a
    # test that says "this is Windows now" is obeyed here too.
    is_windows = on_windows if platform is None else platform
    if is_windows():
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)],
                           capture_output=True, timeout=15, check=False)
            method = "taskkill /T"
        except (OSError, subprocess.SubprocessError):
            method = "taskkill failed"
    else:
        try:
            os.killpg(os.getpgid(process.pid), signal.SIGKILL)
            method = "killpg"
        except (AttributeError, ProcessLookupError, PermissionError, OSError):
            method = "killpg unavailable"
    try:
        process.kill()
        if method == "none":
            method = "process.kill"
    except (AttributeError, ProcessLookupError, OSError):
        pass
    try:
        await asyncio.wait_for(process.wait(), timeout=10)
    except (AttributeError, asyncio.TimeoutError):
        pass
    return method
