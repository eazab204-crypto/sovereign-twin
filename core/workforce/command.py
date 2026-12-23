"""Running the project's own test command, and reporting what actually happened.

The code sandbox runs a string of Python in a folder of its own. That is the
right guard for code nobody has reviewed. A workforce role needs the other
thing: the project's own command, run inside the project, so the tests it runs
are the project's tests and not a copy the role assembled.

So this module starts a process, never a shell. The argv comes from the project
and from nowhere else, the environment is the scrubbed one in :mod:`core.proc`,
the child is capped and its whole tree is ended on timeout, and the answer says
what the exit code was rather than whether the run "looked fine". A non-zero exit
is a failure here even when the output is empty, and a zero exit with a traceback
in the output is still a pass - the exit code is the project's own verdict, and
inventing a second one from text is how a green run becomes a lie.
"""
from __future__ import annotations

import asyncio
import subprocess
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple

from core.proc import child_env, on_windows, resource_limits, terminate_tree, truncate
from core.workforce.project import Project


class CommandError(ValueError):
    """The command is not one this runner will start."""


@dataclass(frozen=True)
class CommandResult:
    """What a run produced, in the terms a reviewer needs."""

    command: Tuple[str, ...]
    cwd: str
    ok: bool
    exit_code: int
    timed_out: bool
    kill_method: str
    stdout: str
    stderr: str
    duration_seconds: float
    timeout_seconds: float
    truncated: bool = False

    @property
    def passed(self) -> bool:
        """The project's own verdict: it exited zero and was not killed."""
        return bool(self.ok and self.exit_code == 0 and not self.timed_out)

    def tail(self, limit: int = 4000) -> str:
        """The end of the output, which is where a test failure is written."""
        text = (self.stdout + self.stderr).strip()
        return text[-int(limit):] if len(text) > int(limit) else text

    def as_dict(self) -> Dict[str, Any]:
        return {
            "command": list(self.command), "cwd": self.cwd, "passed": self.passed,
            "exit_code": self.exit_code, "timed_out": self.timed_out,
            "kill_method": self.kill_method, "stdout": self.stdout, "stderr": self.stderr,
            "duration_seconds": self.duration_seconds,
            "timeout_seconds": self.timeout_seconds, "truncated": self.truncated,
        }


async def run_command(project: Project, *, timeout: float = 120.0,
                      max_output_bytes: int = 65536, memory_mb: int = 1024,
                      cpu_seconds: Optional[int] = None) -> CommandResult:
    """Run the project's test command inside the project and report the outcome."""
    if not isinstance(project, Project):
        raise CommandError(f"a command runs against a Project, not {type(project).__name__}")
    timeout = float(timeout)
    if timeout <= 0:
        raise CommandError(f"the timeout is {timeout}, and a run with no time limit never ends")
    argv = tuple(project.test_command)
    if not argv:
        raise CommandError("the project declares no test command")

    started = time.monotonic()
    timed_out = False
    extra: Dict[str, Any] = {}
    if on_windows():
        # The constant only exists on Windows; asking for it elsewhere is how this
        # line crashed the first time it was tested.
        extra["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    limits = resource_limits(int(memory_mb), int(cpu_seconds or (timeout + 10)), 256)
    process = await asyncio.create_subprocess_exec(
        *argv,
        cwd=str(project.root),
        env=child_env(),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        **({"preexec_fn": limits} if limits is not None else {}),
        **extra,
    )
    kill_method = "none"
    try:
        raw_out, raw_err = await asyncio.wait_for(process.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        timed_out = True
        kill_method = await terminate_tree(process)
        raw_out, raw_err = await process.communicate()

    duration = round(time.monotonic() - started, 3)
    out = (raw_out or b"").decode("utf-8", errors="replace")
    err = (raw_err or b"").decode("utf-8", errors="replace")
    truncated = len(out) > int(max_output_bytes) or len(err) > int(max_output_bytes)
    stdout = truncate(out, int(max_output_bytes), "stdout")
    stderr = truncate(err, int(max_output_bytes), "stderr")
    exit_code = process.returncode if process.returncode is not None else -1
    if timed_out:
        stderr = (stderr + f"\n[workforce] killed after {timeout:g}s timeout").strip()
    elif exit_code < 0:
        stderr = (stderr + f"\n[workforce] killed by signal {-exit_code}").strip()

    return CommandResult(
        command=argv, cwd=str(project.root),
        ok=(exit_code == 0) and not timed_out, exit_code=exit_code, timed_out=timed_out,
        kill_method=kill_method, stdout=stdout, stderr=stderr,
        duration_seconds=duration, timeout_seconds=timeout, truncated=truncated)


def run_command_sync(project: Project, **kwargs: Any) -> CommandResult:
    """``run_command`` for a caller that is not already in an event loop.

    A sub-agent plugin answers synchronously, so the run is driven here. Inside a
    running loop the run goes to its own thread with its own loop: blocking the
    caller's loop on a child process would deadlock the very run that is waiting
    for the answer.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(run_command(project, **kwargs))
    import threading

    outcome: Dict[str, Any] = {}

    def _work() -> None:
        try:
            outcome["result"] = asyncio.run(run_command(project, **kwargs))
        except BaseException as exc:  # noqa: BLE001 - carried to the caller
            outcome["error"] = exc

    worker = threading.Thread(target=_work, name="workforce-command", daemon=True)
    worker.start()
    worker.join()
    if "error" in outcome:
        raise outcome["error"]
    return outcome["result"]
