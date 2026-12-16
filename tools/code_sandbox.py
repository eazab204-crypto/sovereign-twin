"""Isolated Python execution.

Each call gets its own folder under ``workspace/sandbox``, a hard timeout, the
child's stdout/stderr captured, and a list of the files it left behind. The
child never inherits API keys or other secrets from the parent environment.
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from tools.base_tool import BaseTool, ToolError

#: Substrings that mark an environment variable as secret; such variables are
#: stripped before the child process starts.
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

    def __init__(self, sandbox_dir: Any, default_timeout: int = 30) -> None:
        super().__init__()
        self.sandbox_dir = Path(sandbox_dir)
        self.default_timeout = int(default_timeout)
        self.sandbox_dir.mkdir(parents=True, exist_ok=True)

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
                found.add(str(path.relative_to(root)))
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

        process = await asyncio.create_subprocess_exec(
            sys.executable,
            str(script_path),
            cwd=str(run_dir),
            env=self._child_env(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            raw_out, raw_err = await asyncio.wait_for(
                process.communicate(), timeout=float(timeout)
            )
        except asyncio.TimeoutError:
            timed_out = True
            try:
                process.kill()
            except ProcessLookupError:
                pass
            raw_out, raw_err = await process.communicate()

        duration = round(time.monotonic() - started, 3)
        stdout = (raw_out or b"").decode("utf-8", errors="replace")
        stderr = (raw_err or b"").decode("utf-8", errors="replace")
        exit_code = process.returncode if process.returncode is not None else -1

        created = sorted(self._snapshot(run_dir) - before)
        ok = (exit_code == 0) and not timed_out

        if timed_out:
            stderr = (stderr + f"\n[sandbox] killed after {timeout}s timeout").strip()

        return {
            "ok": ok,
            "exit_code": exit_code,
            "timed_out": timed_out,
            "stdout": stdout,
            "stderr": stderr,
            "files_created": created,
            "workdir": str(run_dir),
            "script_path": str(script_path),
            "duration_seconds": duration,
            "timeout_seconds": timeout,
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
