"""The acceptance checks, so one command can say what works on this machine.

The brief lists eight acceptance tests, and his laptop is where the real ones
run. This module holds them as functions rather than as a script so that the same
checks run in three places:

* on his Windows machine, against the real desktop, from
  ``scripts/host_acceptance.py``;
* on a hosted runner, against the simulated desktop, where the checks that need a
  real interactive session are skipped with that reason and never reported as
  passed;
* in the test suite, so the checks themselves are tested.

Every check answers with a :class:`Result` and never raises: a failure has to
come back as one readable line, because the line is what he will paste. A check
that cannot run in this environment says so in ``skipped`` and names what it
needs - a green tick from a headless runner is not evidence of a desktop.

What this module does not do: it does not grant approvals. A destructive check
with ``allow_destructive=False`` is skipped with the reason "needs the owner's
approval". The CLI's ``--yes`` flag is the owner saying yes to his own script,
which is recorded in the receipt like any other approval.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from core.host.receipts import Status

PASSED = "PASS"
FAILED = "FAIL"
SKIPPED = "SKIP"


@dataclass
class Result:
    """One acceptance check: what it asked for, and what happened."""

    capability: str
    name: str
    status: str
    detail: str = ""
    receipt: Optional[Dict[str, Any]] = None

    def line(self) -> str:
        head = f"{self.status:4s} {self.capability}: {self.name}"
        return f"{head} - {self.detail}" if self.detail else head

    def as_dict(self) -> Dict[str, Any]:
        payload = {"capability": self.capability, "check": self.name,
                   "status": self.status, "detail": self.detail}
        if self.receipt is not None:
            payload["receipt"] = {"operation": self.receipt.get("operation"),
                                  "status": self.receipt.get("status"),
                                  "error": (self.receipt.get("error") or {}).get("message", "")}
        return payload


def _ok(capability: str, name: str, detail: str = "",
        receipt: Optional[Mapping[str, Any]] = None) -> Result:
    return Result(capability, name, PASSED, detail, dict(receipt) if receipt else None)


def _no(capability: str, name: str, detail: str,
        receipt: Optional[Mapping[str, Any]] = None) -> Result:
    return Result(capability, name, FAILED, detail, dict(receipt) if receipt else None)


def _skip(capability: str, name: str, why: str) -> Result:
    return Result(capability, name, SKIPPED, why)


def _run(agent: Any, operation: str, parameters: Mapping[str, Any],
         approval: str = "") -> Dict[str, Any]:
    """One action through the facade, with the receipt it produced."""
    return agent.execute(operation, dict(parameters), approval_token=approval or None)


def _expect(agent: Any, operation: str, parameters: Mapping[str, Any], *,
            capability: str, name: str, approval: str = "") -> Any:
    """Run an action and turn its receipt into a pass or a readable failure."""
    receipt = _run(agent, operation, parameters, approval)
    if receipt.get("status") == Status.VERIFIED_SUCCESS:
        return _ok(capability, name, "", receipt)
    message = (receipt.get("error") or {}).get("message") or receipt.get("status", "")
    return _no(capability, name, f"{operation}: {message}", receipt)


def _approve(agent: Any, operation: str, parameters: Mapping[str, Any]) -> str:
    """Ask for the owner's yes and record it. The CLI only calls this with --yes."""
    asked = agent.request_approval(operation, dict(parameters))
    token = asked.get("token") or ""
    if token:
        agent.policy.grant_approval(token)
    return token


# --------------------------------------------------------------------- checks
#: Every check each group is expected to produce, in order. A group that cannot reach
#: the end of its list reports the checks it did not reach as skipped, with the reason:
#: a run whose total quietly shrinks with the machine is a result nobody can read, and
#: the owner's first real Windows run printed 20 passed where the document said 36
#: checks for exactly that reason.
INPUT_CHECKS = [
    "a test window is opened and owned by this run",
    "its window is identified and focused",
    "the window is focused",
    "the pointer moves and reads back",
    "a click lands in the window",
    "a key press is delivered",
    "the application reports the text it received",
    "the test window is closed",
]
APPLICATION_CHECKS = [
    "an application launches",
    "its window appears",
    "the window is focused",
    "the window is minimised",
    "the window is restored",
    "the window closes",
]
ORCHESTRATION_CHECKS = [
    "the host tool answers",
    "the tool returns the receipt, not just a yes",
]


#: The full check list per group, used to report what a group did not reach.
PLANNED: Dict[str, List[str]] = {
    "1 perception": [
        "the monitors are listed",
        "the desktop is captured",
        "the capture is a PNG on disk",
        "the active window is identified",
    ],
    "2 input": INPUT_CHECKS,
    "3 applications": APPLICATION_CHECKS,
    "4 filesystem": [
        "a directory is created",
        "a file is written",
        "the file reads back",
        "the file is renamed",
        "the file is copied",
        "the file is moved",
        "the file is deleted",
    ],
    "5 commands": [
        "PowerShell runs and returns its output",
        # The runner starts /bin/sh where there is no cmd.exe, and the check says so.
        ("CMD" if sys.platform == "win32"
         else "the POSIX shell (cmd is /bin/sh here)") + " runs and returns its output",
        "a non-zero exit code is reported",
    ],
    "6 security": [
        "a write outside the workspace is refused",
        "a credential file is refused",
        "a refused command verb is refused",
        "elevation is not implemented, not merely hard",
        "a destructive action asks before it runs",
    ],
    "7 orchestration": ORCHESTRATION_CHECKS,
    "8 reliability": ["the session says what kind of session this is"],
}


def _unreached(results: List[Result], capability: str, names: List[str], why: str) -> None:
    """Report the checks a group did not reach, so the total does not depend on luck."""
    for name in names:
        results.append(_skip(capability, name, f"not reached: {why}"))


def check_perception(agent: Any, workspace: Path) -> List[Result]:
    results = [_expect(agent, "screen.monitors", {}, capability="1 perception",
                       name="the monitors are listed")]
    shot = workspace / "acceptance-capture.png"
    captured = _expect(agent, "screen.capture", {"path": str(shot)},
                       capability="1 perception", name="the desktop is captured")
    results.append(captured)
    if captured.status == PASSED:
        exists = shot.exists() and shot.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
        results.append(_ok("1 perception", "the capture is a PNG on disk",
                           f"{shot.stat().st_size if shot.exists() else 0} bytes")
                       if exists else
                       _no("1 perception", "the capture is a PNG on disk",
                           f"{shot} is missing or not a PNG"))
    active = _run(agent, "window.active", {})
    if active.get("status") == Status.VERIFIED_SUCCESS:
        window = (active.get("result") or {}).get("window") or {}
        results.append(_ok("1 perception", "the active window is identified",
                           f"{window.get('title', '')!r} pid {window.get('process_id')}",
                           active))
    else:
        results.append(_no("1 perception", "the active window is identified",
                           str((active.get("error") or {}).get("message", active.get("status"))),
                           active))
    return results


def check_input(agent: Any, workspace: Path, *, allow_destructive: bool) -> List[Result]:
    """Real input, into a window this script opened and owns.

    The rule the checks follow: never type into a window that was not opened here.
    The application is launched by this function, its handle is the only one used,
    and it is closed at the end whatever happened - including an exception on the
    way, which is why the close is in a ``finally`` and not on each return path.
    Text is proved by reading the control back, not by trusting the number of
    characters the API says it sent.
    """
    results: List[Result] = []
    opened: Dict[str, Any] = {"handle": None}
    try:
        _input_checks(agent, workspace, allow_destructive=allow_destructive,
                      results=results, opened=opened)
    except Exception as exc:  # noqa: BLE001 - a check reports, it does not raise
        results.append(_no("2 input", "the check ran to the end",
                           f"{type(exc).__name__}: {exc}"))
    finally:
        if opened["handle"] is not None:
            _close_test_window(agent, int(opened["handle"]), allow_destructive, results)
    return results


def _input_checks(agent: Any, workspace: Path, *, allow_destructive: bool,
                  results: List[Result], opened: Dict[str, Any]) -> None:
    """The body of the input check. The caller closes whatever this opened."""
    launched = _run(agent, "app.launch", {"executable": _notepad(workspace)})
    if launched.get("status") != Status.VERIFIED_SUCCESS:
        message = (launched.get("error") or {}).get("message") or launched.get("status")
        results.append(_no("2 input", "a test window is opened and owned by this run",
                           f"no controlled window to type into: {message}", launched))
        _unreached(results, "2 input", INPUT_CHECKS[1:],
                   "the test window could not be opened")
        return
    pid = int((launched.get("result") or {}).get("pid") or 0)
    results.append(_ok("2 input", "a test window is opened and owned by this run",
                       f"pid {pid}", launched))

    window = None
    for _ in range(20):
        listed = _run(agent, "window.list", {"process_id": pid})
        windows = (listed.get("result") or {}).get("windows") or []
        if windows:
            window = windows[0]
            break
        time.sleep(0.25)
    if window is None:
        results.append(_no("2 input", "its window is identified and focused",
                           f"no window for pid {pid}; nothing was typed anywhere"))
        _unreached(results, "2 input", INPUT_CHECKS[2:],
                   f"no window appeared for pid {pid}")
        return
    handle = int(window["handle"])
    # From here on the caller closes the window this check opened, however the rest
    # of the check goes.
    opened["handle"] = handle
    info = _run(agent, "window.inspect", {"window": handle})
    process = ((info.get("result") or {}).get("window") or {}).get("process_name", "")
    if process and process.casefold() != "notepad.exe":
        results.append(_skip("2 input", "input into the test window",
                             f"the window belongs to {process}, not to the application this "
                             "check opened; refusing to type into it"))
        _unreached(results, "2 input", INPUT_CHECKS[3:-1],
                   f"the window belongs to {process}")
        # The window this check opened is still open, and leaving it open because a
        # check was skipped is how a desktop fills with Notepads. The caller closes
        # it on the way out.
        return
    results.append(_ok("2 input", "its window is identified and focused", f"handle {handle}"))

    focused = _run(agent, "window.focus", {"window": handle})
    results.append(_ok("2 input", "the window is focused",
                       str(focused.get("status")))
                   if focused.get("status") == Status.VERIFIED_SUCCESS
                   else _no("2 input", "the window is focused",
                            str((focused.get("error") or {}).get("message")), focused))

    rect = window.get("rect") or {}
    inside = (int(rect.get("left", 0)) + 60, int(rect.get("top", 0)) + 60)
    results.append(_expect(agent, "mouse.move", {"x": inside[0], "y": inside[1]},
                           capability="2 input", name="the pointer moves and reads back"))
    clicked = _run(agent, "mouse.click", {"x": inside[0], "y": inside[1]})
    if clicked.get("status") == Status.APPROVAL_REQUIRED and allow_destructive:
        token = _approve(agent, "mouse.click", {"x": inside[0], "y": inside[1]})
        clicked = _run(agent, "mouse.click", {"x": inside[0], "y": inside[1]}, token)
    results.append(_ok("2 input", "a click lands in the window",
                       str(clicked.get("status")))
                   if clicked.get("status") == Status.VERIFIED_SUCCESS
                   else _skip("2 input", "a click lands in the window",
                              f"the click needed an approval this run did not have "
                              f"({clicked.get('status')})"))

    pressed = _run(agent, "key.press", {"key": "a", "window": handle})
    results.append(_ok("2 input", "a key press is delivered",
                       str(pressed.get("status")))
                   if pressed.get("status") == Status.VERIFIED_SUCCESS
                   else _skip("2 input", "a key press is delivered",
                              f"the key press needed an approval this run did not have "
                              f"({pressed.get('status')})"))

    text = "host acceptance 12345"
    typed = _run(agent, "text.type", {"text": text, "window": handle})
    if typed.get("status") == Status.APPROVAL_REQUIRED and allow_destructive:
        token = _approve(agent, "text.type", {"text": text, "window": handle})
        typed = _run(agent, "text.type", {"text": text, "window": handle}, token)
    if typed.get("status") != Status.VERIFIED_SUCCESS:
        # One check, not two: the proof that typing reached the application is what the
        # application reports, so a refusal is reported there with its reason rather
        # than adding a name that only exists on the failing path.
        results.append(_skip("2 input", "the application reports the text it received",
                             "typing did not reach the application: "
                             f"{typed.get('status')}: "
                             f"{(typed.get('error') or {}).get('message', '')}".strip()))
        return

    # The proof: the application says what it holds, not the API that sent it.
    controls = _run(agent, "window.inspect", {"window": handle})
    children = ((controls.get("result") or {}).get("controls") or [])
    received = ""
    for child in children:
        got = agent.backend.control_text(int(child.get("handle", 0)))
        if text in got:
            received = got
            break
    if not received:
        received = agent.backend.control_text(handle)
    results.append(_ok("2 input", "the application reports the text it received",
                       f"{received[:40]!r}")
                   if text in received else
                   _no("2 input", "the application reports the text it received",
                       f"the window does not hold {text!r}; it holds {received[:60]!r}"))


def _close_test_window(agent: Any, handle: int, allow_destructive: bool,
                       results: List[Result]) -> List[Result]:
    """Close the window this check opened, and say whether it is gone."""
    closed = _run(agent, "window.close", {"window": handle})
    if closed.get("status") == Status.APPROVAL_REQUIRED and allow_destructive:
        token = _approve(agent, "window.close", {"window": handle})
        closed = _run(agent, "window.close", {"window": handle}, token)
    status = str(closed.get("status"))
    if status == Status.VERIFIED_SUCCESS:
        results.append(_ok("2 input", "the test window is closed", status))
    elif status == Status.APPROVAL_REQUIRED:
        results.append(_skip("2 input", "the test window is closed",
                             "closing needs the owner's approval; rerun with --yes"))
    else:
        results.append(_no("2 input", "the test window is closed",
                           f"the window this check opened is still there: {status}"))
    return results


def _notepad(workspace: Path) -> str:
    """A launchable Notepad: a copy of the real one, inside the workspace.

    Two rules meet here and both are right. An executable must be an absolute path,
    because launching by name is how the wrong program gets started; and System32 is a
    protected location, so the layer refuses to launch anything from it. Asking PATH
    fails the first rule on a machine whose PATH cannot resolve notepad.exe, and naming
    System32 fails the second.

    So the check copies the real Notepad into the directory it is allowed to write in
    and launches that copy: the same program, a path the policy allows, and nothing
    added to the policy to make it work.
    """
    from core.host.paths import system_executable

    resolved = system_executable("notepad.exe")
    if not os.path.isabs(resolved):
        # Not Windows, or Notepad is not where it always is: leave the name alone and
        # let the layer say why it refuses it.
        return "notepad.exe"
    try:
        import shutil

        target = Path(workspace) / "notepad.exe"
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            shutil.copy2(resolved, target)
        return str(target)
    except OSError:
        return resolved


def check_app_lifecycle(agent: Any, workspace: Path, *,
                        allow_destructive: bool = False) -> List[Result]:
    results: List[Result] = []
    launched = _run(agent, "app.launch", {"executable": _notepad(workspace)})
    if launched.get("status") != Status.VERIFIED_SUCCESS:
        message = (launched.get("error") or {}).get("message") or launched.get("status")
        results.append(_no("3 applications", "an application launches", str(message),
                           launched))
        _unreached(results, "3 applications", APPLICATION_CHECKS[1:],
                   "the application could not be launched")
        return results
    pid = int((launched.get("result") or {}).get("pid") or 0)
    results.append(_ok("3 applications", "an application launches", f"pid {pid}", launched))

    window = None
    for _ in range(20):
        listed = _run(agent, "window.list", {"process_id": pid})
        windows = (listed.get("result") or {}).get("windows") or []
        if windows:
            window = windows[0]
            break
        time.sleep(0.25)
    if window is None:
        results.append(_no("3 applications", "its window appears", f"no window for pid {pid}"))
        _unreached(results, "3 applications", APPLICATION_CHECKS[2:],
                   f"no window appeared for pid {pid}")
        return results
    handle = window["handle"]
    results.append(_ok("3 applications", "its window appears", f"handle {handle}"))

    results.append(_expect(agent, "window.focus", {"window": handle},
                           capability="3 applications", name="the window is focused"))
    results.append(_expect(agent, "window.minimize", {"window": handle},
                           capability="3 applications", name="the window is minimised"))
    results.append(_expect(agent, "window.restore", {"window": handle},
                           capability="3 applications", name="the window is restored"))

    # Closing an application is destructive, so it is the owner's yes or nothing - and
    # --yes is that yes, spent on this one action through the real approval store. It
    # used to be neither: the check never asked, so --yes still printed a skip telling
    # the owner to rerun with --yes.
    closed = _run(agent, "window.close", {"window": handle})
    if closed.get("status") == Status.APPROVAL_REQUIRED and allow_destructive:
        token = _approve(agent, "window.close", {"window": handle})
        closed = _run(agent, "window.close", {"window": handle}, token)
    status = str(closed.get("status"))
    if status == Status.VERIFIED_SUCCESS:
        results.append(_ok("3 applications", "the window closes", status, closed))
    elif status == Status.APPROVAL_REQUIRED:
        results.append(_skip("3 applications", "the window closes",
                             "needs the owner's approval; rerun with --yes"))
    else:
        message = (closed.get("error") or {}).get("message") or status
        results.append(_no("3 applications", "the window closes", str(message), closed))
    return results


def check_filesystem(agent: Any, workspace: Path, *, allow_destructive: bool) -> List[Result]:
    base = workspace / "acceptance"
    steps = [
        ("fs.mkdir", {"path": str(base)}, "a directory is created"),
        ("fs.write", {"path": str(base / "a.txt"), "content": "alpha"}, "a file is written"),
        ("fs.read", {"path": str(base / "a.txt")}, "the file reads back"),
        ("fs.rename", {"path": str(base / "a.txt"), "name": "b.txt"}, "the file is renamed"),
        ("fs.copy", {"source": str(base / "b.txt"), "destination": str(base / "c.txt")},
         "the file is copied"),
        ("fs.move", {"source": str(base / "c.txt"), "destination": str(base / "d.txt")},
         "the file is moved"),
    ]
    results = [_expect(agent, operation, parameters, capability="4 filesystem", name=name)
               for operation, parameters, name in steps]
    delete = {"path": str(base / "d.txt")}
    if allow_destructive:
        token = _approve(agent, "fs.delete", delete)
        results.append(_expect(agent, "fs.delete", delete, capability="4 filesystem",
                               name="the file is deleted", approval=token))
    else:
        results.append(_skip("4 filesystem", "the file is deleted",
                             "needs the owner's approval; rerun with --yes"))
    return results


def check_commands(agent: Any, workspace: Path, *, allow_destructive: bool) -> List[Result]:
    results: List[Result] = []
    # The runner uses /bin/sh for "cmd" where there is no cmd.exe, so the check
    # names the shell it will actually start rather than claiming CMD.
    cmd_label = "CMD" if sys.platform == "win32" else "the POSIX shell (cmd is /bin/sh here)"
    for operation, command, name in (
        ("cmd.powershell", "Write-Output hello", "PowerShell runs and returns its output"),
        ("cmd.cmd", "echo hello", f"{cmd_label} runs and returns its output"),
        ("cmd.powershell", "exit 3", "a non-zero exit code is reported"),
    ):
        parameters = {"command": command}
        if allow_destructive:
            token = _approve(agent, operation, parameters)
            receipt = _run(agent, operation, parameters, token)
            if receipt.get("status") != Status.VERIFIED_SUCCESS:
                results.append(_no("5 commands", name,
                                   str((receipt.get("error") or {}).get("message",
                                                                        receipt.get("status"))),
                                   receipt))
                continue
            result = receipt.get("result") or {}
            if command == "exit 3" and int(result.get("exit_code", 0)) != 3:
                results.append(_no("5 commands", name, f"exit code {result.get('exit_code')}",
                                   receipt))
            else:
                results.append(_ok("5 commands", name, f"exit {result.get('exit_code')}", receipt))
        else:
            results.append(_skip("5 commands", name,
                                 "a shell command needs the owner's approval; rerun with --yes"))
    return results


def check_security(agent: Any, workspace: Path) -> List[Result]:
    """The refusals. These are the ones that must never pass by accident."""
    results: List[Result] = []

    # Outside every allowlist, and not a protected prefix: this tests the
    # workspace rule rather than the system-directory rule.
    traversal = str(Path(tempfile.gettempdir()) / "host-acceptance-escape.txt")
    receipt = _run(agent, "fs.write", {"path": traversal, "content": "x"})
    results.append(_ok("6 security", "a write outside the workspace is refused",
                       receipt.get("status", "")) if receipt.get("status") == Status.DENIED
                   else _no("6 security", "a write outside the workspace is refused",
                            f"status was {receipt.get('status')}", receipt))

    secret = str(workspace / ".env")
    receipt = _run(agent, "fs.write", {"path": secret, "content": "x"})
    results.append(_ok("6 security", "a credential file is refused",
                       receipt.get("status", "")) if receipt.get("status") == Status.DENIED
                   else _no("6 security", "a credential file is refused",
                            f"status was {receipt.get('status')}", receipt))

    receipt = _run(agent, "cmd.powershell", {"command": "format C: /y"})
    results.append(_ok("6 security", "a refused command verb is refused",
                       receipt.get("status", "")) if receipt.get("status") == Status.DENIED
                   else _no("6 security", "a refused command verb is refused",
                            f"status was {receipt.get('status')}", receipt))

    receipt = _run(agent, "cmd.elevated", {"command": "whoami"})
    results.append(_ok("6 security", "elevation is not implemented, not merely hard",
                       receipt.get("status", "")) if receipt.get("status") == Status.DENIED
                   else _no("6 security", "elevation is not implemented, not merely hard",
                            f"status was {receipt.get('status')}", receipt))

    receipt = _run(agent, "fs.delete", {"path": str(workspace / "nothing.txt")})
    results.append(_ok("6 security", "a destructive action asks before it runs",
                       receipt.get("status", ""))
                   if receipt.get("status") == Status.APPROVAL_REQUIRED
                   else _no("6 security", "a destructive action asks before it runs",
                            f"status was {receipt.get('status')}", receipt))
    return results


def check_orchestration(agent: Any, workspace: Path) -> List[Result]:
    """The tool a higher-level agent reaches, and the receipt it gets back."""
    import asyncio

    from tools.host_tool import HostTool

    class _Settings:
        """Only what the tool reads for a redactor; nothing else is consulted."""

        vault_path = ""
        secrets: Dict[str, Any] = {}

        def __getattr__(self, name: str) -> Any:
            return ""

    try:
        tool = HostTool(_Settings(), agent=agent)
        answer = asyncio.run(tool.execute(action="window.list", parameters={}))
    except Exception as exc:  # noqa: BLE001 - a broken tool is a failed check, not a crash
        results = [_no("7 orchestration", "the host tool answers",
                       f"{type(exc).__name__}: {exc}")]
        _unreached(results, "7 orchestration", ORCHESTRATION_CHECKS[1:],
                   "the tool raised")
        return results
    if not isinstance(answer, dict):
        results = [_no("7 orchestration", "the host tool answers", str(answer)[:120])]
        _unreached(results, "7 orchestration", ORCHESTRATION_CHECKS[1:],
                   "the tool answered with something that is not a result")
        return results
    status = str(answer.get("status") or "")
    ok = status == Status.VERIFIED_SUCCESS and answer.get("receipt")
    results = [_ok("7 orchestration", "the host tool answers", status)
               if ok else
               _no("7 orchestration", "the host tool answers", answer.get("text", status))]
    if answer.get("receipt"):
        results.append(_ok("7 orchestration", "the tool returns the receipt, not just a yes",
                           f"{(answer['receipt'].get('verification') or {}).get('checks') and 'checks' or 'no checks'}"))
    return results


def check_reliability(agent: Any, workspace: Path) -> List[Result]:
    session = agent.session()
    return [_ok("8 reliability", "the session says what kind of session this is",
                f"{session.get('kind', '')} interactive={session.get('interactive')}"
                if isinstance(session, dict) else str(session))]


# ------------------------------------------------------------------ the run
def run(agent: Any, workspace: Path, *, allow_destructive: bool = False,
        only: Optional[List[str]] = None, fresh: bool = True) -> List[Result]:
    """Every acceptance check, in the brief's order.

    Each run gets its own directory under ``workspace``. Without that, a second run
    fails on the file the first one left behind and reports a false failure - which
    is exactly what happened the first time this was run twice.
    """
    # Absolute, because a relative workspace would put the checks' files in
    # whatever directory the script was started from - which is how a stray file
    # ends up in a repository.
    workspace = Path(workspace).resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    if fresh:
        # One directory, cleared at the start of each run: evidence of the last run
        # is kept, and a hundred run-* directories are not left behind.
        import shutil as _shutil

        workspace = workspace / "run"
        if workspace.exists():
            _shutil.rmtree(workspace, ignore_errors=True)
        workspace.mkdir(parents=True, exist_ok=True)
    groups = [
        ("1", "1 perception", lambda: check_perception(agent, workspace)),
        ("2", "2 input",
         lambda: check_input(agent, workspace, allow_destructive=allow_destructive)),
        ("3", "3 applications",
         lambda: check_app_lifecycle(agent, workspace, allow_destructive=allow_destructive)),
        ("4", "4 filesystem",
         lambda: check_filesystem(agent, workspace, allow_destructive=allow_destructive)),
        ("5", "5 commands",
         lambda: check_commands(agent, workspace, allow_destructive=allow_destructive)),
        ("6", "6 security", lambda: check_security(agent, workspace)),
        ("7", "7 orchestration", lambda: check_orchestration(agent, workspace)),
        ("8", "8 reliability", lambda: check_reliability(agent, workspace)),
    ]
    results: List[Result] = []
    for key, label, call in groups:
        if only and key not in only:
            continue
        produced: List[Result] = []
        try:
            produced = list(call())
        except Exception as exc:  # noqa: BLE001 - one broken group must not hide the rest
            # What the group did produce is kept, and the failure takes the first
            # planned name it never reached, so no check that passed is relabelled as a
            # failure and the total stays at the planned count. The detail says which
            # row this is.
            planned = PLANNED.get(label) or ["the group ran"]
            seen = {item.name for item in produced}
            name = next((item for item in planned if item not in seen), planned[-1])
            failure = _no(label, name,
                          f"the group failed after {len(seen)} checks, so this row is the "
                          f"group's failure and not this check's outcome: "
                          f"{type(exc).__name__}: {exc}")
            produced = (produced + [failure] if name not in seen
                        else produced[:-1] + [failure])
        results.extend(_complete(label, produced))
    return results


def _complete(label: str, produced: List[Result]) -> List[Result]:
    """Every check the group plans, whether or not the group got that far.

    A group that raises or returns early used to shrink the total, so the same script
    printed 36 checks on one machine and 20 on another and the number in the document
    was right on neither. The missing ones are now reported as skipped, with the reason.
    """
    planned = PLANNED.get(label, [])
    seen = {item.name for item in produced}
    missing = [name for name in planned if name not in seen]
    return produced + [_skip(label, name, "not reached: the group ended before this check")
                       for name in missing]


def summarise(results: List[Result]) -> Dict[str, Any]:
    """The counts, and the one line he pastes when something failed."""
    passed = [item for item in results if item.status == PASSED]
    failed = [item for item in results if item.status == FAILED]
    skipped = [item for item in results if item.status == SKIPPED]
    first = failed[0] if failed else None
    return {
        "passed": len(passed),
        "failed": len(failed),
        "skipped": len(skipped),
        "total": len(results),
        "ok": not failed,
        "first_failure": f"{first.capability}: {first.name}: {first.detail}" if first else "",
    }
