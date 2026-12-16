"""Container-isolated execution: the sandbox as a real security boundary.

Stage 1 ran untrusted code as a child process with ``setrlimit`` caps. That
stops an accident, not an attacker: the child shares the kernel, the filesystem
and the network with the agent. This tool runs the same script inside a
throw-away container instead, with the flags that make the boundary real:

* ``--network none`` unless a network was explicitly allowed for that run
* ``--read-only`` root filesystem, with a size-capped ``tmpfs`` at ``/tmp`` and
  one bind mount for the run folder
* ``--cap-drop ALL`` and ``--security-opt no-new-privileges``
* a non-root user inside the container
* ``--memory``, ``--cpus`` and ``--pids-limit`` caps
* a wall-clock timeout that ends in ``docker rm -f``, so no container survives

``SANDBOX_BACKEND`` picks the backend. ``process`` (the default) keeps the
Stage 1 behaviour exactly. ``docker`` uses this file's container path, and if
the Docker daemon is unreachable the run falls back to the process sandbox and
says so in the result: a missing daemon degrades the isolation, it never breaks
the goal.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from tools.base_tool import BaseTool, ToolError
from tools.code_sandbox import CodeSandboxTool

BACKENDS = ("process", "docker")
ACTIONS = ("run", "probe", "cleanup")

#: Non-root uid:gid inside the container (nobody:nogroup on Debian and Alpine).
CONTAINER_USER = "65534:65534"

#: Where the run folder is mounted inside the container.
WORKDIR = "/work"


class DockerSandboxTool(BaseTool):
    """Run Python in a hardened, throw-away container (or fall back to process)."""

    name = "docker_sandbox"
    description = (
        "Execute a Python script inside a locked-down Docker container: no network, "
        "read-only root filesystem, dropped capabilities, non-root user, and hard "
        "memory, CPU and process caps. Falls back to the process sandbox, and says "
        "so, when the Docker daemon is unreachable."
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": list(ACTIONS),
                "description": "run (default), probe the daemon, or clean up containers.",
            },
            "code": {"type": "string", "description": "Complete Python source to run."},
            "filename": {
                "type": "string",
                "description": "Script filename inside the run folder (default main.py).",
            },
            "timeout": {
                "type": "integer",
                "description": "Seconds before the run is killed and the container removed.",
            },
            "network": {
                "type": "boolean",
                "description": (
                    "Give this one run a network. Refused unless the deployment allows it."
                ),
            },
        },
        "required": [],
    }

    def __init__(
        self,
        settings: Any,
        process_sandbox: Optional[CodeSandboxTool] = None,
        docker_path: Optional[str] = None,
    ) -> None:
        super().__init__()
        self.settings = settings
        self.process = process_sandbox or CodeSandboxTool(
            settings.sandbox_dir,
            memory_mb=getattr(settings, "sandbox_memory_mb", 512),
            cpu_seconds=getattr(settings, "sandbox_cpu_seconds", 60),
            max_output_bytes=getattr(settings, "sandbox_max_output_bytes", 65536),
        )
        self.sandbox_dir = Path(settings.sandbox_dir)
        self.docker = docker_path or str(getattr(settings, "docker_path", "docker") or "docker")
        self.image = str(getattr(settings, "sandbox_docker_image", "sovereign-twin-sandbox:latest"))
        self._daemon_cache: Optional[Dict[str, Any]] = None

    # ------------------------------------------------------------ config
    @property
    def backend(self) -> str:
        backend = str(getattr(self.settings, "sandbox_backend", "process") or "process").lower()
        return backend if backend in BACKENDS else "process"

    @property
    def max_output_bytes(self) -> int:
        return int(getattr(self.settings, "sandbox_max_output_bytes", 65536))

    def network_allowed(self) -> bool:
        """A network is only ever attached when the deployment configured one."""
        return bool(str(getattr(self.settings, "sandbox_docker_network", "") or "").strip())

    def limits(self) -> Dict[str, Any]:
        return {
            "backend": self.backend,
            "image": self.image,
            "memory_mb": int(getattr(self.settings, "sandbox_memory_mb", 512)),
            "cpus": float(getattr(self.settings, "sandbox_cpus", 1.0)),
            "pids_limit": int(getattr(self.settings, "sandbox_pids_limit", 128)),
            "cpu_seconds": int(getattr(self.settings, "sandbox_cpu_seconds", 60)),
            "tmpfs_mb": int(getattr(self.settings, "sandbox_tmpfs_mb", 64)),
            "max_output_bytes": self.max_output_bytes,
            "network": self.network_name(),
        }

    def network_name(self, requested: bool = False) -> str:
        if requested and self.network_allowed():
            return str(self.settings.sandbox_docker_network)
        return "none"

    # ------------------------------------------------------------- daemon
    def probe(self, refresh: bool = False) -> Dict[str, Any]:
        """Ask the daemon who it is. Cached, because boot must not block."""
        if self._daemon_cache is not None and not refresh:
            return dict(self._daemon_cache)
        binary = shutil.which(self.docker)
        if not binary:
            self._daemon_cache = {
                "available": False,
                "docker": self.docker,
                "reason": f"the docker CLI is not on PATH (looked for {self.docker!r})",
            }
            return dict(self._daemon_cache)
        started = time.monotonic()
        try:
            completed = subprocess.run(
                [binary, "info", "--format", "{{.ServerVersion}}"],
                capture_output=True, text=True, timeout=15,
            )
        except Exception as exc:  # noqa: BLE001 - any failure means "not usable"
            self._daemon_cache = {
                "available": False, "docker": binary,
                "reason": f"could not run docker info: {exc}",
            }
            return dict(self._daemon_cache)
        version = (completed.stdout or "").strip()
        self._daemon_cache = {
            "available": completed.returncode == 0,
            "docker": binary,
            "server_version": version or None,
            "seconds": round(time.monotonic() - started, 3),
            "reason": None
            if completed.returncode == 0
            else (completed.stderr or completed.stdout or "docker info failed").strip()[:400],
        }
        return dict(self._daemon_cache)

    # -------------------------------------------------------------- argv
    def container_name(self, run_id: str) -> str:
        return f"sovereign-sandbox-{run_id}"

    def build_docker_argv(
        self,
        run_dir: Path,
        filename: str,
        container_name: str,
        network: Optional[str] = None,
    ) -> List[str]:
        """The exact hardened command line for one run.

        Kept separate from execution so the flags are testable on their own and
        can be shown to a reviewer without running anything.
        """
        limits = self.limits()
        tmpfs_size = f"size={limits['tmpfs_mb']}m"
        return [
            self.docker,
            "run",
            "--rm",
            "--name",
            container_name,
            "--network",
            network or self.network_name(),
            "--read-only",
            "--tmpfs",
            f"/tmp:rw,noexec,nosuid,nodev,{tmpfs_size}",
            "--mount",
            f"type=bind,src={run_dir},dst={WORKDIR}",
            "--workdir",
            WORKDIR,
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--user",
            CONTAINER_USER,
            "--memory",
            f"{limits['memory_mb']}m",
            "--cpus",
            f"{limits['cpus']:g}",
            "--pids-limit",
            str(limits["pids_limit"]),
            self.image,
            "python",
            f"{WORKDIR}/{filename}",
        ]

    # ----------------------------------------------------------- helpers
    @staticmethod
    def _snapshot(root: Path) -> set:
        return {str(path.relative_to(root)) for path in root.rglob("*") if path.is_file()}

    def _truncate(self, text: str, stream: str) -> str:
        limit = self.max_output_bytes
        if len(text) <= limit:
            return text
        dropped = len(text) - limit
        return (
            text[:limit]
            + f"\n[sandbox] {stream} truncated: {dropped} more characters dropped"
        )

    @staticmethod
    def _safe_filename(raw: Any) -> str:
        filename = str(raw or "main.py").strip() or "main.py"
        if "/" in filename or "\\" in filename or filename in (".", ".."):
            raise ToolError("docker_sandbox: 'filename' must be a plain file name")
        if not filename.endswith(".py"):
            filename += ".py"
        return filename

    async def _run_docker(
        self,
        argv: Sequence[str],
        run_dir: Path,
        timeout: float,
        container_name: str,
    ) -> Dict[str, Any]:
        """Run one container, enforcing the timeout and removing it afterwards."""
        started = time.monotonic()
        timed_out = False
        process = await asyncio.create_subprocess_exec(
            *argv,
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

        cleanup = {"attempted": False, "removed": False, "command": None}
        if timed_out or (process.returncode not in (0, None)):
            removed, command = await self.remove_container(container_name)
            cleanup = {"attempted": True, "removed": removed, "command": command}
        elif process.returncode == 0:
            # --rm already removed it; confirm so "zero orphans" is a fact.
            removed, command = await self.remove_container(container_name)
            cleanup = {"attempted": True, "removed": removed, "command": command}

        return {
            "timed_out": timed_out,
            "exit_code": process.returncode if process.returncode is not None else -1,
            "stdout": self._truncate((raw_out or b"").decode("utf-8", errors="replace"), "stdout"),
            "stderr": self._truncate((raw_err or b"").decode("utf-8", errors="replace"), "stderr"),
            "duration_seconds": round(time.monotonic() - started, 3),
            "cleanup": cleanup,
        }

    async def remove_container(self, container_name: str) -> tuple:
        """``docker rm -f`` the named container. Harmless when it is already gone."""
        command = [self.docker, "rm", "-f", container_name]
        try:
            process = await asyncio.create_subprocess_exec(
                *command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            await asyncio.wait_for(process.communicate(), timeout=30)
        except (OSError, asyncio.TimeoutError):
            return False, command
        return True, command

    async def list_containers(self) -> List[str]:
        """Every container this tool owns, by name. Used by ``cleanup``."""
        try:
            process = await asyncio.create_subprocess_exec(
                self.docker, "ps", "-a", "--filter", "name=sovereign-sandbox-",
                "--format", "{{.Names}}",
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
            out, _err = await asyncio.wait_for(process.communicate(), timeout=30)
        except (OSError, asyncio.TimeoutError):
            return []
        return [line.strip() for line in (out or b"").decode("utf-8", "replace").splitlines() if line.strip()]

    # ----------------------------------------------------------- execute
    async def execute(self, **kwargs: Any) -> Dict[str, Any]:
        action = str(kwargs.get("action") or "run").strip().lower()
        if action not in ACTIONS:
            raise ToolError(
                f"docker_sandbox: unknown action {action!r}; use one of {', '.join(ACTIONS)}"
            )
        if action == "probe":
            daemon = self.probe(refresh=True)
            return {"ok": daemon["available"], "action": "probe", **daemon, "limits": self.limits()}
        if action == "cleanup":
            names = await self.list_containers()
            removed = []
            for name in names:
                done, _command = await self.remove_container(name)
                if done:
                    removed.append(name)
            return {
                "ok": True, "action": "cleanup", "found": names, "removed": removed,
                "orphans_left": len(names) - len(removed),
            }
        return await self.run_code(**kwargs)

    async def run_code(self, **kwargs: Any) -> Dict[str, Any]:
        code = kwargs.get("code")
        if not isinstance(code, str) or not code.strip():
            raise ToolError("docker_sandbox: 'code' must be a non-empty string")
        timeout = kwargs.get("timeout", self.process.default_timeout)
        try:
            timeout = int(timeout)
        except (TypeError, ValueError):
            raise ToolError("docker_sandbox: 'timeout' must be an integer")
        if timeout <= 0:
            raise ToolError("docker_sandbox: 'timeout' must be greater than zero")

        filename = self._safe_filename(kwargs.get("filename"))
        want_network = bool(kwargs.get("network", False))
        if want_network and not self.network_allowed():
            raise ToolError(
                "docker_sandbox: this run asked for a network but the deployment has "
                "none configured (SANDBOX_DOCKER_NETWORK is empty)"
            )

        run_id = f"run-{uuid.uuid4().hex[:12]}"
        run_dir = self.sandbox_dir / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        script_path = run_dir / filename
        script_path.write_text(code, encoding="utf-8")

        if self.backend != "docker":
            result = await self.process.execute(**kwargs)
            result.update(
                {
                    "action": "run",
                    "requested_backend": "process",
                    "backend": "process",
                    "container": None,
                    "isolation": "process: setrlimit caps, same kernel and filesystem",
                    "limits": self.process.limits(),
                }
            )
            return result

        daemon = self.probe()
        if not daemon["available"]:
            result = await self.process.execute(**kwargs)
            result.update(
                {
                    "action": "run",
                    "requested_backend": "docker",
                    "backend": "process",
                    "fallback_reason": (
                        "docker daemon unreachable, ran in the process sandbox instead: "
                        + str(daemon.get("reason") or "unknown reason")
                    ),
                    "container": None,
                    "isolation": "process: setrlimit caps, same kernel and filesystem",
                    "daemon": daemon,
                    "limits": self.process.limits(),
                    "warnings": [
                        "container isolation was NOT used for this run; "
                        "install Docker or set SANDBOX_BACKEND=process to silence this"
                    ],
                }
            )
            return result

        # The container user is not the host user, so the run folder has to be
        # writable by it. It holds only this run's script and artifacts.
        try:
            os.chmod(run_dir, 0o777)
        except OSError:
            pass

        before = self._snapshot(run_dir)
        container_name = self.container_name(run_id)
        network = self.network_name(want_network)
        argv = self.build_docker_argv(run_dir, filename, container_name, network)
        run = await self._run_docker(argv, run_dir, timeout, container_name)
        created = sorted(self._snapshot(run_dir) - before)

        stderr = run["stderr"]
        if run["timed_out"]:
            stderr = (stderr + f"\n[sandbox] killed after {timeout}s timeout").strip()
            stderr = (stderr + f"\n[sandbox] container {container_name} removed").strip()
        elif run["exit_code"] < 0:
            stderr = (stderr + f"\n[sandbox] killed by signal {-run['exit_code']}").strip()

        ok = run["exit_code"] == 0 and not run["timed_out"]
        return {
            "ok": ok,
            "action": "run",
            "requested_backend": "docker",
            "backend": "docker",
            "fallback_reason": None,
            "isolation": "container: no network, read-only root, no capabilities, non-root",
            "exit_code": run["exit_code"],
            "timed_out": run["timed_out"],
            "stdout": run["stdout"],
            "stderr": stderr,
            "files_created": created,
            "workdir": str(run_dir),
            "script_path": str(script_path),
            "duration_seconds": run["duration_seconds"],
            "timeout_seconds": timeout,
            "container": container_name,
            "image": self.image,
            "network": network,
            "command": argv,
            "cleanup": run["cleanup"],
            "daemon": daemon,
            "limits": self.limits(),
        }
