"""Isolated Python execution.

Each call gets its own folder under ``workspace/sandbox``, a hard wall-clock
timeout, OS-level limits on memory, CPU time and file size (``setrlimit`` via
``preexec_fn`` on POSIX), captured stdout/stderr capped at a fixed size, and a
list of the files it left behind. The child never inherits API keys or other
secrets from the parent environment.
"""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from tools.base_tool import BaseTool, ToolError

try:  # POSIX only; the guardrails degrade to "timeout only" elsewhere.
    import resource
except ImportError:  # pragma: no cover - Windows
    resource = None  # type: ignore[assignment]

#: Substrings that mark an environment variable as secret; such variables are
#: stripped before the child process starts.
#: SIGXCPU does not exist on Windows, where reading it raised out of every run.
_SIGXCPU = getattr(signal, "SIGXCPU", None)

_SECRET_MARKERS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "PASSWD", "CREDENTIAL")

#: Variables the child genuinely needs to run Python sanely.
_ENV_ALLOWLIST = (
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


class CodeSandboxTool(BaseTool):
    """Execute Python in a throw-away folder with a timeout."""

    name = "code_sandbox"
    description = (
        "Execute a Python script in an isolated working folder. Returns stdout, "
        "stderr, the exit code, and every file the script created."
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "code": {
                "type": "string",
                "description": "Complete Python source to run.",
            },
            "timeout": {
                "type": "integer",
                "description": "Seconds before the run is killed (default 30).",
            },
            "filename": {
                "type": "string",
                "description": "Script filename inside the run folder (default main.py).",
            },
        },
        "required": ["code"],
    }

    def __init__(
        self,
        sandbox_dir: Any,
        default_timeout: int = 30,
        memory_mb: int = 512,
        cpu_seconds: int = 60,
        max_output_bytes: int = 65536,
        max_file_mb: int = 64,
    ) -> None:
        super().__init__()
        self.sandbox_dir = Path(sandbox_dir)
        self.default_timeout = int(default_timeout)
        self.memory_mb = int(memory_mb)
        self.cpu_seconds = int(cpu_seconds)
        self.max_output_bytes = int(max_output_bytes)
        self.max_file_mb = int(max_file_mb)
        self.sandbox_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------ guardrails
    @property
    def limits_enforced(self) -> bool:
        """True when the OS-level limits below can actually be applied."""
        return resource is not None

    def warnings(self) -> List[str]:
        """What a caller has to know before trusting this run's boundary."""
        if self.limits_enforced:
            return []
        return [
            "this run had no OS resource caps: setrlimit is unavailable on this "
            "platform, so a runaway script is stopped by the timeout only. Use "
            "SANDBOX_BACKEND=docker when the code is not yours."
        ]

    def limits(self) -> Dict[str, Any]:
        """The per-run limits, for logs and for the tool result."""
        return {
            "memory_mb": self.memory_mb,
            "cpu_seconds": self.cpu_seconds,
            "max_output_bytes": self.max_output_bytes,
            "max_file_mb": self.max_file_mb,
            "enforced": self.limits_enforced,
            # Said out loud on every run: without setrlimit this is a timeout,
            # not a boundary, and a report must not be able to imply otherwise.
            "isolation": (
                "process: setrlimit caps on memory, CPU time and file size, "
                "same kernel and filesystem"
                if self.limits_enforced else
                "timeout only: this platform has no setrlimit, so a runaway script "
                "is stopped by the clock and nothing else"
            ),
        }

    def _limit_child(self):
        """Build the ``preexec_fn`` that caps the child's resources.

        Runs in the child between fork and exec, so it can only use
        async-signal-safe work: ``os`` and ``resource`` calls. Every limit is
        clamped to the current hard limit, and a limit the platform refuses is
        skipped rather than killing the run.
        """
        if resource is None:  # pragma: no cover - Windows
            return None

        memory_bytes = self.memory_mb * 1024 * 1024
        file_bytes = self.max_file_mb * 1024 * 1024
        cpu_soft = max(1, self.cpu_seconds)
        wanted = (
            (resource.RLIMIT_AS, (memory_bytes, memory_bytes)),
            (resource.RLIMIT_DATA, (memory_bytes, memory_bytes)),
            (resource.RLIMIT_CPU, (cpu_soft, cpu_soft + 2)),
            (resource.RLIMIT_FSIZE, (file_bytes, file_bytes)),
            (resource.RLIMIT_CORE, (0, 0)),
        )

        def _apply() -> None:
            # Own process group, so a timeout can take the whole tree down.
            try:
                os.setsid()
            except OSError:
                pass
            for what, (soft, hard) in wanted:
                try:
                    _, current_hard = resource.getrlimit(what)
                    if current_hard != resource.RLIM_INFINITY:
                        soft = min(soft, current_hard)
                        hard = min(hard, current_hard)
                    resource.setrlimit(what, (soft, hard))
                except (ValueError, OSError):
                    continue

        return _apply

    @staticmethod
    def _on_windows() -> bool:
        """One seam for the platform question, so a test can answer it both ways."""
        return os.name == "nt"

    async def _terminate_tree(self, process: Any) -> str:
        """End the child and what it started, on the platform we are actually on.

        POSIX: the child runs in its own process group (``os.setsid`` in the
        pre-exec hook), so one ``killpg`` takes the group down. Windows: there is
        no ``killpg`` and no ``getpgid`` - calling them raised ``AttributeError``
        out of the timeout handler and left the child running - so the tree is
        ended with ``taskkill /T``, which walks the parent/child links at the
        moment it runs. That walk is not a job object: a grandchild that
        re-parents before the walk, or one that detaches into its own session,
        can survive it. The direct child is always killed as well, and its exit is
        awaited, so nothing here returns while the process we started is alive.
        """
        import asyncio as _asyncio

        method = "none"
        if self._on_windows():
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
            await _asyncio.wait_for(process.wait(), timeout=10)
        except (AttributeError, _asyncio.TimeoutError):
            pass
        return method

    def _truncate(self, text: str, stream: str) -> str:
        """Cap captured output so a noisy script cannot exhaust the caller."""
        if len(text) <= self.max_output_bytes:
            return text
        dropped = len(text) - self.max_output_bytes
        return (
            text[: self.max_output_bytes]
            + f"\n[sandbox] {stream} truncated: {dropped} more characters dropped"
        )

    # ------------------------------------------------------------- helpers
    @staticmethod
    def _child_env() -> Dict[str, str]:
        env: Dict[str, str] = {}
        for key in _ENV_ALLOWLIST:
            value = os.environ.get(key)
            if value is not None:
                env[key] = value
        env.setdefault("PATH", os.defpath)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        # Belt and braces: drop anything that still looks like a secret.
        for key in list(env):
            if any(marker in key.upper() for marker in _SECRET_MARKERS):
                env.pop(key, None)
        return env

    @staticmethod
    def _snapshot(root: Path) -> Set[str]:
        found: Set[str] = set()
        for path in root.rglob("*"):
            if path.is_file():
                # as_posix: the caller compares these names, so they read the
                # same on Windows as on Linux.
                found.add(path.relative_to(root).as_posix())
        return found

    # ------------------------------------------------------------- execute
    async def execute(self, **kwargs: Any) -> Dict[str, Any]:
        code = kwargs.get("code")
        if not isinstance(code, str) or not code.strip():
            raise ToolError("code_sandbox: 'code' must be a non-empty string")

        timeout = kwargs.get("timeout", self.default_timeout)
        try:
            timeout = int(timeout)
        except (TypeError, ValueError):
            raise ToolError("code_sandbox: 'timeout' must be an integer")
        if timeout <= 0:
            raise ToolError("code_sandbox: 'timeout' must be greater than zero")

        filename = str(kwargs.get("filename") or "main.py")
        if "/" in filename or "\\" in filename or filename in (".", ".."):
            raise ToolError("code_sandbox: 'filename' must be a plain file name")
        if not filename.endswith(".py"):
            filename += ".py"

        run_id = f"run-{uuid.uuid4().hex[:12]}"
        run_dir = self.sandbox_dir / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        script_path = run_dir / filename
        script_path.write_text(code, encoding="utf-8")

        before = self._snapshot(run_dir)
        started = time.monotonic()
        timed_out = False

        # A new process group on Windows too, so a tree kill has a tree to kill.
        extra = {}
        if self._on_windows():
            # The constant only exists on Windows; asking for it elsewhere is
            # how this line crashed the first time it was tested.
            extra["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            str(script_path),
            cwd=str(run_dir),
            env=self._child_env(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            # preexec_fn is a POSIX parameter; passing it at all on Windows is a
            # ValueError, so it is only passed where it means something.
            **({"preexec_fn": self._limit_child()} if not self._on_windows() else {}),
            **extra,
        )
        kill_method = "none"
        try:
            raw_out, raw_err = await asyncio.wait_for(
                process.communicate(), timeout=float(timeout)
            )
        except asyncio.TimeoutError:
            timed_out = True
            kill_method = await self._terminate_tree(process)
            raw_out, raw_err = await process.communicate()

        duration = round(time.monotonic() - started, 3)
        stdout = self._truncate((raw_out or b"").decode("utf-8", errors="replace"), "stdout")
        stderr = self._truncate((raw_err or b"").decode("utf-8", errors="replace"), "stderr")
        exit_code = process.returncode if process.returncode is not None else -1

        created = sorted(self._snapshot(run_dir) - before)
        ok = (exit_code == 0) and not timed_out

        if timed_out:
            stderr = (stderr + f"\n[sandbox] killed after {timeout}s timeout").strip()
        elif _SIGXCPU is not None and exit_code == -_SIGXCPU:
            stderr = (
                stderr + f"\n[sandbox] killed after {self.cpu_seconds}s of CPU time"
            ).strip()
        elif exit_code < 0:
            stderr = (stderr + f"\n[sandbox] killed by signal {-exit_code}").strip()

        return {
            "ok": ok,
            "exit_code": exit_code,
            "timed_out": timed_out,
            # How the tree was ended, so a report can say what actually happened.
            "kill_method": kill_method,
            "stdout": stdout,
            "stderr": stderr,
            "files_created": created,
            "workdir": str(run_dir),
            "script_path": str(script_path),
            "duration_seconds": duration,
            "timeout_seconds": timeout,
            "limits": self.limits(),
            "warnings": self.warnings(),
        }

    # -------------------------------------------------------- maintenance
    def clean(self, run_id: Optional[str] = None) -> List[str]:
        """Delete one run folder, or every run folder. Returns what was removed."""
        import shutil

        removed: List[str] = []
        targets = [self.sandbox_dir / run_id] if run_id else sorted(self.sandbox_dir.glob("run-*"))
        for target in targets:
            if target.is_dir():
                shutil.rmtree(target, ignore_errors=True)
                removed.append(str(target))
        return removed
