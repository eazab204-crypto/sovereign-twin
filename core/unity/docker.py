"""Run the Editor in a container, with the host side outside it.

The GameCI editor image has Unity and a bare Python, and no pip: this project's ``core``
package imports its dependencies at import time, so the host code cannot run in there. It
does not need to. The contract is two files, so the split is the obvious one - the host
writes the request and reads the response on the machine that has Python, and the Editor
runs in the container that has Unity, with both directories mounted.

The license is a mounted directory for the same reason: activation writes
``Unity_lic.ulf`` into the Editor's home, and a second container only sees it if that
directory is the same one.

Nothing here prints or stores a credential. The account is passed to the activation
container as two environment variables and is never part of a command line this module
builds.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from core.unity.bridge import (DEFAULT_METHOD, BridgeRequest, BridgeResult,
                               parse_response)
from core.unity.provenance import failed

#: Where the project and the bridge directory are mounted inside the container.
PROJECT_MOUNT = "/project"
BRIDGE_MOUNT = "/bridge"

#: Where the Editor keeps its license inside the GameCI images, as root - which is
#: how the image itself runs Unity, and the only user that can write the mounted
#: directory the runner creates.
LICENSE_HOME = "/root/.local/share/unity3d/Unity"

#: The Editor binary inside the GameCI images.
UNITY_BINARY = "/opt/unity/Editor/Unity"


class DockerUnavailable(RuntimeError):
    """There is no docker on this machine, so no container can be run."""


def docker_available() -> bool:
    return shutil.which("docker") is not None


def _base_command(image: str, project: Path, bridge_dir: Path,
                  license_dir: Optional[Path], env: Mapping[str, str]) -> List[str]:
    command = [
        "docker", "run", "--rm",
        "--user", "0",
        "--volume", f"{project.resolve()}:{PROJECT_MOUNT}",
        "--volume", f"{bridge_dir.resolve()}:{BRIDGE_MOUNT}",
        "--workdir", PROJECT_MOUNT,
    ]
    if license_dir is not None:
        license_dir.mkdir(parents=True, exist_ok=True)
        command += ["--volume", f"{license_dir.resolve()}:{LICENSE_HOME}"]
    for name, value in env.items():
        command += ["--env", f"{name}={value}"]
    # The image goes last, after every option: without it docker reads the Editor binary
    # as the image name, which is how the first attempt failed.
    command.append(image)
    return command


def _run(command: List[str], timeout_s: float) -> Dict[str, Any]:
    try:
        completed = subprocess.run(command, capture_output=True, text=True, timeout=timeout_s)
    except FileNotFoundError as exc:  # docker is not installed
        raise DockerUnavailable(f"docker is not available: {exc}") from exc
    except subprocess.TimeoutExpired:
        return {"status": "hung", "exit_code": None, "tail": [], "command": command}
    tail = [line for line in (completed.stdout + completed.stderr).splitlines() if line][-40:]
    return {"status": "completed" if completed.returncode == 0 else "failed",
            "exit_code": completed.returncode, "tail": tail, "command": command}


#: The file Unity writes when an activation succeeds. If it is already in the mounted
#: directory there is nothing to activate: activating again spends a seat for nothing and
#: fails outright when the account has none to give.
LICENSE_FILE = "Unity_lic.ulf"


def already_licensed(license_dir: Any) -> bool:
    return bool(license_dir) and (Path(license_dir) / LICENSE_FILE).is_file()


def activate(image: str, project: Any, *, license_dir: Any, email: str, password: str,
             timeout_s: float = 900.0) -> Dict[str, Any]:
    """Activate the Editor once, into ``license_dir``. The account is never printed."""
    with tempfile.TemporaryDirectory() as bridge_dir:
        command = _base_command(image, Path(project), Path(bridge_dir), Path(license_dir),
                                {"UNITY_EMAIL": email, "UNITY_PASSWORD": password})
        command += [UNITY_BINARY, "-batchmode", "-quit", "-nographics",
                    "-username", email, "-password", password,
                    "-projectPath", PROJECT_MOUNT, "-logFile", "-"]
        receipt = _run(command, timeout_s)
    # The command line holds the account; it is dropped before the receipt travels.
    receipt.pop("command", None)
    return receipt


def run_operation(image: str, project: Any, operation: str, *,
                  parameters: Optional[Mapping[str, Any]] = None,
                  license_dir: Any = None, method: str = DEFAULT_METHOD,
                  timeout_s: float = 900.0) -> BridgeResult:
    """One operation: the host writes the request, the container's Editor answers it."""
    if not docker_available():
        raise DockerUnavailable("docker is not available, so the Editor cannot be run here")
    project_path = Path(project)
    with tempfile.TemporaryDirectory() as bridge_dir:
        request = BridgeRequest(operation=operation, parameters=dict(parameters or {}),
                                project=PROJECT_MOUNT)
        request.write(Path(bridge_dir) / "request.json")
        response_path = Path(bridge_dir) / "response.json"
        command = _base_command(
            image, project_path, Path(bridge_dir),
            Path(license_dir) if license_dir is not None else None,
            {"SOVEREIGN_TWIN_REQUEST": f"{BRIDGE_MOUNT}/request.json",
             "SOVEREIGN_TWIN_RESPONSE": f"{BRIDGE_MOUNT}/response.json"})
        command += [UNITY_BINARY, "-batchmode", "-quit", "-nographics",
                    "-projectPath", PROJECT_MOUNT, "-executeMethod", method, "-logFile", "-"]
        receipt = _run(command, timeout_s)
        if not response_path.is_file():
            detail = (f"the Editor wrote no response file; the container ended as "
                      f"{receipt['status']!r} with exit code {receipt.get('exit_code')}")
            return BridgeResult(status="failed", implementation="unknown", error=detail,
                                receipt=receipt, provenance=failed(detail).provenance)
        try:
            payload = json.loads(response_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return BridgeResult(status="failed", implementation="unknown",
                                error=f"the response file is not JSON: {exc}", receipt=receipt,
                                provenance=failed(str(exc)).provenance)
        try:
            return parse_response(payload, receipt=receipt)
        except Exception as exc:  # BridgeError, but keep the shape
            return BridgeResult(status="failed", implementation="unknown", error=str(exc),
                                receipt=receipt, provenance=failed(str(exc)).provenance)
