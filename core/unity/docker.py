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
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

from core.unity.bridge import (DEFAULT_METHOD, BridgeRequest, BridgeResult,
                               parse_response)
from core.unity.provenance import failed

#: Where the project and the bridge directory are mounted inside the container.
PROJECT_MOUNT = "/project"
BRIDGE_MOUNT = "/bridge"

#: The home directory both containers run with, mounted from the license directory. Unity
#: keeps its license under the home directory, and the licensing client writes the
#: entitlement somewhere under it too - the first attempt mounted only the Editor's own
#: subdirectory and the entitlement landed outside the mount, so the next container could
#: not see it. One home, one mount, and everything either of them writes is cached.
LICENSE_HOME = "/unity-home"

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
        command += ["--volume", f"{license_dir.resolve()}:{LICENSE_HOME}",
                    "--env", f"HOME={LICENSE_HOME}"]
    for name, value in env.items():
        command += ["--env", f"{name}={value}"]
    # The image goes last, after every option: without it docker reads the Editor binary
    # as the image name, which is how the first attempt failed.
    command.append(image)
    return command


#: Anything after one of these on a command line is a secret and never printed.
_SECRET_FLAGS = ("-password", "-serial")

#: Environment names whose value is a credential. The name is kept, the value is not.
_SECRET_ENV = ("UNITY_PASSWORD", "UNITY_EMAIL")


def redact(command: Sequence[str]) -> List[str]:
    """The command with every value that could be a credential replaced.

    ``--env`` is handled by name rather than wholesale: the rest of the environment this
    module passes is the two file paths of the contract, and hiding those would make the
    printed command useless for the question it exists to answer.
    """
    out: List[str] = []
    hide_next = False
    for item in command:
        if hide_next:
            out.append("***")
            hide_next = False
            continue
        if item in _SECRET_FLAGS:
            out.append(item)
            hide_next = True
            continue
        if item.startswith("-") and "=" in item:
            name = item.split("=", 1)[0]
            if name in _SECRET_ENV:
                out.append(f"{name}=***")
                continue
        if "=" in item and item.split("=", 1)[0] in _SECRET_ENV:
            name = item.split("=", 1)[0]
            out.append(f"{name}=***")
            continue
        out.append(item)
    return out


#: The lines of a batchmode log that answer "why". The tail of a Unity log is allocator
#: noise - the first attempt printed memory-profiler counters and nothing about the
#: license - so the interesting lines are selected by what they say, not by where they are.
_DIAGNOSTIC = re.compile(
    r"(?i)(licens|entitle|activat|serial|seat|machine|refus|denied|unauthor|forbidden|"
    r"invalid|exception|fatal|abort|no valid|not found|failed|error)")


def diagnostic(lines: Sequence[str], limit: int = 40) -> List[str]:
    """The lines worth reading, in the order the Editor wrote them."""
    picked: List[str] = []
    for line in lines:
        if not _DIAGNOSTIC.search(line) or line in picked:
            continue
        picked.append(line)
        if len(picked) >= limit:
            break
    return picked


def redact_text(text: str, secrets: Sequence[str]) -> str:
    """The same text with any credential in it replaced.

    GitHub masks a secret it recognises, but this output is also read on a terminal by
    whoever runs the demo, and an account name in a log is a credential's other half.
    """
    out = text
    for value in secrets:
        if value and len(value) >= 3:
            out = out.replace(value, "***")
    return out


def _run(command: List[str], timeout_s: float) -> Dict[str, Any]:
    """Run docker, keeping its stdout and stderr apart and its exit code as it was.

    Merging the two loses the one distinction that matters when a container dies before
    Unity starts: docker writes to stderr, Unity writes to stdout, and a run that shows
    only docker's pull lines never reached the Editor.
    """
    try:
        completed = subprocess.run(command, capture_output=True, text=True, timeout=timeout_s)
    except FileNotFoundError as exc:  # docker is not installed
        raise DockerUnavailable(f"docker is not available: {exc}") from exc
    except subprocess.TimeoutExpired:
        return {"status": "hung", "exit_code": None, "stdout_tail": [], "stderr_tail": [],
                "argv": redact(command)}
    stdout = [line for line in completed.stdout.splitlines() if line]
    stderr = [line for line in completed.stderr.splitlines() if line]
    return {
        "status": "completed" if completed.returncode == 0 else "failed",
        "exit_code": completed.returncode,
        "stdout_head": stdout[:8],
        "stdout_diagnostic": diagnostic(stdout),
        "stderr_diagnostic": diagnostic(stderr),
        "stdout_tail": stdout[-40:],
        "stderr_tail": stderr[-40:],
        "argv": redact(command),
    }


#: What an activation leaves behind. The entitlement file is what Unity 2022.3 actually
#: needs - it is written by the image's own activation, not by the Editor - and the .ulf is
#: the older form a serial activation produces. Either one means the seat is already spent.
LICENSE_FILES = ("UnityEntitlementLicense.xml", "Unity_lic.ulf")

#: The older name, kept because the report and the tests talk about the .ulf by name.
LICENSE_FILE = "Unity_lic.ulf"


#: A license file smaller than this is a fragment, not a license.
MIN_LICENSE_BYTES = 1024


def license_state(license_dir: Any) -> Dict[str, Any]:
    """Whether the cached license is usable, and why not when it is not.

    A container that exited 1 can leave a partial file behind, and a partial file would
    make every later run skip activation and fail somewhere else - the worst kind of
    caching bug, because the evidence for it is one run further away.
    """
    if not license_dir:
        return {"usable": False, "reason": "no license directory was given", "bytes": 0}
    present = [path for path in Path(license_dir).rglob("*")
               if path.is_file() and path.name in LICENSE_FILES]
    if not present:
        return {"usable": False, "bytes": 0,
                "reason": f"there is neither {LICENSE_FILES[0]} nor {LICENSE_FILES[1]} "
                          "anywhere under the license directory"}
    reasons = []
    for path in present:
        name = path.name
        try:
            data = path.read_bytes()
        except OSError as exc:
            reasons.append(f"{name} could not be read: {exc}")
            continue
        text = data.decode("utf-8", errors="replace")
        if len(data) < MIN_LICENSE_BYTES:
            reasons.append(f"{name} is {len(data)} bytes, which is a fragment rather than "
                           "a license")
            continue
        if "<?xml" not in text[:200] or "<" not in text[200:]:
            reasons.append(f"{name} does not parse as the XML file Unity writes")
            continue
        return {"usable": True, "bytes": len(data), "file": str(path),
                "reason": f"a {name} from an earlier run, at {path}"}
    return {"usable": False, "bytes": 0, "reason": "; ".join(reasons)}


def already_licensed(license_dir: Any) -> bool:
    return bool(license_state(license_dir)["usable"])


#: The licensing client the Editor ships, which is what activates a Personal seat. The
#: Editor itself cannot: it authenticates with -username/-password, resolves entitlements,
#: finds no activation for the machine and stops. GameCI's own activation step runs this
#: binary, not the Editor, and that is the difference between their green job and our red
#: ones.
LICENSING_CLIENT = "/opt/unity/Editor/Data/Resources/Licensing/Client/Unity.Licensing.Client"

#: The line the client prints when a seat was assigned. Personal activation exits 1 even
#: when it succeeded - GameCI reads this line rather than the code - so this script does
#: too, and prints both.
ACTIVATION_MARKER = "Next license update check is after"

#: Activate the account, then report what it left behind. The credential is read from the
#: environment by the client, never written into a command line this project builds.
ACTIVATION_SCRIPT = (
    'C=' + LICENSING_CLIENT + '; '
    'if [ ! -x "$C" ]; then echo "activation: no licensing client at $C"; exit 3; fi; '
    'F="--activate-all"; if "$C" --help 2>&1 | grep -q -- "--include-personal"; '
    'then F="$F --include-personal"; fi; '
    'echo "activation: $C $F"; '
    '"$C" $F --username "$UNITY_EMAIL" --password "$UNITY_PASSWORD" > /tmp/activate.log 2>&1; '
    'rc=$?; echo "activation-exit:$rc"; cat /tmp/activate.log; '
    'find ' + LICENSE_HOME + ' -name "*lic*" -o -name "*.xml" -o -name "*.ulf" 2>/dev/null | head -20; '
    'if find ' + LICENSE_HOME + ' -name UnityEntitlementLicense.xml | grep -q .; then exit 0; fi; '
    'if grep -q "' + ACTIVATION_MARKER + '" /tmp/activate.log; then exit 0; fi; exit 1'
)


def activation_command(image: str, license_dir: Any) -> List[str]:
    """The container that activates the account, built so it can be inspected in a test.

    The credentials are passed by name, not by value: docker takes them from the
    environment of the process that starts the container, so neither the password nor the
    account is ever part of an argv this project builds.
    """
    return ["docker", "run", "--rm", "--user", "0",
            "--env", f"HOME={LICENSE_HOME}",
            "--env", "UNITY_EMAIL", "--env", "UNITY_PASSWORD",
            "--volume", f"{Path(license_dir).resolve()}:{LICENSE_HOME}",
            image, "bash", "-lc", ACTIVATION_SCRIPT]


def activate(image: str, *, license_dir: Any, timeout_s: float = 900.0) -> Dict[str, Any]:
    """Activate once, into ``license_dir``, through the image's own entrypoint."""
    missing = [name for name in ("UNITY_EMAIL", "UNITY_PASSWORD") if not os.environ.get(name)]
    if missing:
        return {"status": "refused", "exit_code": None, "argv": [],
                "stdout_diagnostic": [], "stderr_diagnostic": [],
                "reason": f"activation needs {', '.join(missing)} in the environment"}
    return _run(activation_command(image, license_dir), timeout_s)


#: Where the licensing client keeps its own account of the refusal. The Editor's log says
#: the license was not accepted; this one says why, and it is inside the container's home.
_FORENSIC_SCRIPT = (
    "ls -lR " + LICENSE_HOME + " 2>&1 | head -40; "
    'for f in $(find ' + LICENSE_HOME + ' -iname "*licens*" -type f 2>/dev/null'
    ' | head -5); do echo "== $f"; tail -n 60 "$f"; done'
)


def license_forensics(image: str, *, license_dir: Any, timeout_s: float = 300.0) -> Dict[str, Any]:
    """Ask the container what its licensing client wrote when it refused.

    A refusal without this log is a guess about seats. With it, the answer is in the file:
    the account's entitlement, the activation count, or the endpoint it could not reach.
    """
    command = ["docker", "run", "--rm", "--user", "0",
               "--volume", f"{Path(license_dir).resolve()}:{LICENSE_HOME}", image,
               "bash", "-lc", _FORENSIC_SCRIPT]
    return _run(command, timeout_s)


def probe(image: str, project: Any, *, timeout_s: float = 300.0) -> Dict[str, Any]:
    """Ask the container what it has, before asking it to do anything.

    One container, one question: is the Editor binary at the path this module will pass to
    it, and what does it say its version is? A run that fails here never reached Unity, and
    that is a different problem from a licensing refusal.
    """
    command = ["docker", "run", "--rm", "--user", "0",
               "--volume", f"{Path(project).resolve()}:{PROJECT_MOUNT}",
               "--workdir", PROJECT_MOUNT, image,
               "bash", "-lc",
               f"ls -l {UNITY_BINARY}; {UNITY_BINARY} -version 2>&1 | head -5; "
               f"echo probe-exit:$?"]
    return _run(command, timeout_s)


#: Unity's own switch for running tests in a batch Editor. The bridge cannot answer this
#: one: a project that does not compile never reaches an `-executeMethod`, so the Editor has
#: to be the one that compiles and reports.
def run_tests(image: str, project: Any, *, license_dir: Any = None,
              platform: str = "EditMode", timeout_s: float = 1800.0) -> Dict[str, Any]:
    """Run the project's tests in the container and read the results file it writes."""
    from core.unity.testrun import parse_results

    if not docker_available():
        raise DockerUnavailable("docker is not available, so the tests cannot be run here")
    with tempfile.TemporaryDirectory() as bridge_dir:
        results = Path(bridge_dir) / "results.xml"
        command = _base_command(image, Path(project), Path(bridge_dir),
                                Path(license_dir) if license_dir is not None else None, {})
        # No -quit here: Unity quits by itself when the run finishes, and -quit ends the
        # Editor before the tests do, which is how the first attempt wrote no results file.
        command += [UNITY_BINARY, "-batchmode", "-nographics",
                    "-projectPath", PROJECT_MOUNT, "-runTests", "-testPlatform", platform,
                    "-testResults", f"{BRIDGE_MOUNT}/results.xml", "-logFile", "-"]
        receipt = _run(command, timeout_s)
        text = results.read_text(encoding="utf-8", errors="replace") if results.is_file() else ""
    run = parse_results(text)
    return {"receipt": receipt, "run": run}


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
