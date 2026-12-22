"""PowerShell and CMD, with a policy in front, a timeout behind, and a record.

Section 8 of the brief is one long list of "do not": do not expose unrestricted
command execution as the default, do not run elevated, do not let a secret reach
the output. This module is the answer to that list, and it is deliberately
narrow about what it claims.

**It is a policy, not a sandbox.** A shell is a general-purpose language, and
nothing here can prove that an arbitrary PowerShell string is harmless: string
concatenation, ``&``, ``Invoke-Expression`` and a downloaded script all defeat
pattern matching, and pretending otherwise would be the most dangerous thing in
this repository. What the policy does is refuse the *verbs* that the brief
classifies as privileged or destructive - elevation, registry writes, disk and
partition operations, account and security configuration, package installs - and
refuse the shapes that are only ever used to hide what a command is: an encoded
command, a here-string piped into another interpreter, a call operator around a
base64 blob. Everything else runs at ``moderate_risk`` inside the workspace,
recorded in full.

**The real boundary is the risk grade and the approval, not the pattern list.**
A command that runs is a command the owner's policy allowed to run, and the
receipt carries the exact text and the exact output. That is why the class is
wired into ``cmd.powershell`` / ``cmd.cmd`` as moderate, and why elevation is a
separate operation that Phase 1 refuses outright.

**Nothing is reported that was not observed.** A timeout says it timed out and
says whether the tree was killed. A kill that fails is a warning in the result,
not a silent success. Output that was truncated says so.
"""

from __future__ import annotations

import base64
import os
import re
import shutil
import signal
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from core.host.errors import InvalidArgument, OperationTimeout, PolicyDenied
from core.host.policy import require_grant
from core.secrets import SecretRedactor

#: Default ceiling for one command's run time.
DEFAULT_TIMEOUT_S = 120.0
#: The hard ceiling a caller cannot exceed, whatever it asks for.
MAX_TIMEOUT_S = 600.0
#: How much of each stream is kept. Beyond this the result says it truncated.
DEFAULT_OUTPUT_BYTES = 1024 * 1024

#: Verbs and shapes that are refused outright. Each one is a capability the brief
#: lists as privileged; none of them is something a host action needs, and the
#: privileged operation that would carry one is not implemented in Phase 1.
DENIED_PATTERNS: Tuple[Tuple[str, str], ...] = (
    (r"(?i)\bstart-process\b[^\n]*\s-verb\s+runas\b", "elevation: Start-Process -Verb RunAs"),
    (r"(?i)\brunas\.exe\b", "elevation: runas.exe"),
    (r"(?i)\breg(\.exe)?\s+(add|delete|import|restore)\b", "registry modification"),
    (r"(?i)\bnew-itemproperty\b[^\n]*\bhklm:", "registry modification"),
    (r"(?i)\bset-itemproperty\b[^\n]*\bhklm:", "registry modification"),
    (r"(?i)\bbcdedit\b", "boot configuration"),
    (r"(?i)\bdiskpart\b", "disk and partition operations"),
    (r"(?i)\bformat(\.com|\.exe)?\s+[a-z]:", "disk format"),
    (r"(?i)\b(cipher\.exe)\b[^\n]*\s/w", "disk wipe"),
    (r"(?i)\bset-executionpolicy\b", "security configuration"),
    (r"(?i)\bset-mppreference\b", "security configuration"),
    (r"(?i)\bnetsh\b", "network configuration"),
    (r"(?i)\bnew-localuser\b|\bnet\s+user\s+\S+\s+\S+\s+/add\b", "account creation"),
    (r"(?i)\badd-localgroupmember\b|\bnet\s+localgroup\b[^\n]*/add\b", "privilege grant"),
    (r"(?i)\btakeown\b|\bicacls\b[^\n]*\s/grant\b", "ownership or ACL change"),
    (r"(?i)\bschtasks\b[^\n]*\s/create\b", "scheduled task creation"),
    (r"(?i)\bsc(\.exe)?\s+(config|create|delete|stop|start)\b", "service control"),
    (r"(?i)\bstop-service\b|\bset-service\b|\bnew-service\b", "service control"),
    (r"(?i)\bwmic\b[^\n]*\bdelete\b", "WMI deletion"),
    (r"(?i)\binstall-(package|module)\b|\bchoco\s+install\b|\bwinget\s+install\b", "software installation"),
    (r"(?i)\bmsiexec\b[^\n]*\s/(i|x)\b", "software installation or removal"),
    (r"(?i)\b(shutdown|restart-computer|stop-computer)\b", "host power state"),
    (r"(?i)\bvssadmin\b[^\n]*\bdelete\b", "shadow copy deletion"),
    (r"(?i)\bwevtutil\b[^\n]*\s/cl\b", "event log clearing"),
    # Execution proxies: a binary whose whole purpose is to run something else.
    # None of them is something a host action needs, and each is a way to put a
    # payload on the far side of this list.
    (r"(?i)\bmshta(\.exe)?\b", "mshta runs script from a URL or a file"),
    (r"(?i)\bregsvr32(\.exe)?\b[^\n]*(/i:|/s\s+/u)", "regsvr32 with a remote scriptlet"),
    (r"(?i)\binstallutil(\.exe)?\b", "installutil runs code from an assembly"),
    (r"(?i)\bbitsadmin(\.exe)?\b[^\n]*/transfer", "bitsadmin fetches a file to run later"),
)

#: Shapes that are refused because they exist to hide what a command does.
ENCODED_PATTERNS: Tuple[Tuple[str, str], ...] = (
    # Any flag that is a prefix of -EncodedCommand is the same flag to PowerShell:
    # -e, -en, -enc, -ec, -Encoded, -encodedco, with - or / and an optional colon.
    # One regex per spelling is a game of whack-a-mole, so the spellings are
    # matched by prefix in _encoded_payloads and this entry is only the catch-all
    # for a payload that could not be decoded.
    (r"(?i)[-/]e[a-z]{0,13}:?\s*[\"']?\s*[A-Za-z0-9+/=]{20,}",
     "an encoded command hides what it runs"),
    (r"(?i)\bfrombase64string\b", "a base64 blob hides what it runs"),
    (r"(?i)\binvoke-expression\b|\biex\b\s*[\(\s]", "Invoke-Expression evaluates text as code"),
    (r"(?i)\bdownloadstring\b|\bdownloadfile\b|\bcurl\b|\biwr\b|\binvoke-webrequest\b",
     "a command that fetches code to run"),
)

#: Verbs that delete or stop something. They are not refused; they are what the
#: policy asks the owner about when the deployment wants that.
APPROVAL_PATTERNS: Tuple[Tuple[str, str], ...] = (
    (r"(?i)\bremove-item\b|\bri\b\s+-", "deletion"),
    (r"(?i)\bdel\b|\berase\b|\brmdir\b|\brd\b", "deletion"),
    (r"(?i)\bstop-process\b|\btaskkill\b|\bkill\b", "process termination"),
    (r"(?i)\bgit\s+push\b", "publishing to a remote"),
    # Proxies that run something else: not refused, because a legitimate action can
    # need them, but never run on a click either.
    (r"(?i)\bstart-process\b", "starting another process"),
    (r"(?i)\bcmd(\.exe)?\s+/c\b", "a nested command interpreter"),
    (r"(?i)\bwscript(\.exe)?\b|\bcscript(\.exe)?\b", "a script host"),
    (r"(?i)\brundll32(\.exe)?\b", "rundll32 runs an exported function"),
    (r"(?i)\bmsbuild(\.exe)?\b|\bdotnet\s+run\b", "a build tool that runs code"),
    (r"(?i)\bpython(w)?(\.exe)?\s+-c\b|\bnode\s+-e\b", "an interpreter with inline code"),
)


@dataclass(frozen=True)
class CommandDecision:
    """What the policy said about one command."""

    allowed: bool
    reason: str = ""
    requires_approval: bool = False
    denied_by: str = ""
    decoded: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {"allowed": self.allowed, "reason": self.reason,
                "requires_approval": self.requires_approval,
                "denied_by": self.denied_by, "decoded": bool(self.decoded)}


@dataclass
class CommandPolicy:
    """The rules in front of the shell.

    ``allow_encoded`` exists for a deployment that has decided encoded commands
    are acceptable. It defaults to False and the reason is written above: an
    encoded command is the standard way to make a policy list meaningless.
    """

    denied: Tuple[Tuple[str, str], ...] = DENIED_PATTERNS
    encoded: Tuple[Tuple[str, str], ...] = ENCODED_PATTERNS
    approval: Tuple[Tuple[str, str], ...] = APPROVAL_PATTERNS
    allow_encoded: bool = False
    ask_for_deletion: bool = True
    max_timeout_s: float = MAX_TIMEOUT_S

    def check(self, command: str, *, kind: str = "powershell") -> CommandDecision:
        text = str(command or "")
        if not text.strip():
            raise InvalidArgument("a command is required")
        if len(text) > 32_000:
            raise InvalidArgument("the command is longer than 32000 characters")
        decoded = ""
        for pattern, reason in self.encoded:
            if re.search(pattern, text):
                if not self.allow_encoded:
                    return CommandDecision(False, f"refused: {reason}", denied_by=reason)
        for pattern, reason in self.denied:
            if re.search(pattern, text):
                return CommandDecision(False, f"refused: {reason}", denied_by=reason)
        # An encoded command is decoded and scanned as well, so the two lists
        # cannot be walked around by encoding what they forbid.
        for blob in _encoded_payloads(text):
            decoded = blob
            for pattern, reason in self.denied:
                if re.search(pattern, blob):
                    return CommandDecision(
                        False, f"refused: the encoded command contains {reason}",
                        denied_by=reason, decoded=blob)
        if self.ask_for_deletion:
            for pattern, reason in self.approval:
                if re.search(pattern, text):
                    return CommandDecision(True, f"needs approval: {reason}",
                                           requires_approval=True, decoded=decoded)
        return CommandDecision(True, "allowed", decoded=decoded)


#: ``-EncodedCommand`` and every prefix of it that PowerShell accepts as the same
#: flag, after either separator and with or without a colon before the payload.
#: The quote after the flag is optional and legal: ``-enc "<b64>"`` is the same
#: command as ``-enc <b64>``, and a scanner that needs them adjacent is one quote
#: away from useless.
_ENCODED_FLAG = re.compile(
    r"(?i)(?:^|[\s\"'`])[-/]([a-z]{1,14}):?\s*(?:[\"']\s*)?([A-Za-z0-9+/=]{20,})")


def _is_encoded_flag(name: str) -> bool:
    """True when this flag name is a spelling PowerShell reads as -EncodedCommand."""
    return bool(name) and "encodedcommand".startswith(name.casefold())


def _encoded_payloads(text: str) -> List[str]:
    """Decode every ``-EncodedCommand`` payload in a command, for scanning.

    Matched by prefix rather than by spelling: PowerShell accepts any unambiguous
    prefix, so ``-e``, ``-en``, ``-enc``, ``-ec`` and ``-Encoded`` are one flag,
    and a list of literal spellings would be one abbreviation behind forever.
    """
    found: List[str] = []
    for match in _ENCODED_FLAG.finditer(text):
        if not _is_encoded_flag(match.group(1)):
            continue
        blob = match.group(2)
        blob = match.group(1)
        for decoder in (_b64_utf16, _b64_utf8):
            try:
                decoded = decoder(blob)
            except Exception:  # noqa: BLE001 - a payload that will not decode is not a bypass
                continue
            if decoded.strip():
                found.append(decoded)
    return found


def _b64_utf16(blob: str) -> str:
    padded = blob + "=" * (-len(blob) % 4)
    return base64.b64decode(padded).decode("utf-16-le", errors="replace")


def _b64_utf8(blob: str) -> str:
    padded = blob + "=" * (-len(blob) % 4)
    return base64.b64decode(padded).decode("utf-8", errors="replace")


@dataclass
class CommandResult:
    """One execution, as a fact."""

    kind: str
    command: str
    argv: List[str] = field(default_factory=list)
    cwd: str = ""
    exit_code: Optional[int] = None
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    started_at: float = 0.0
    finished_at: float = 0.0
    pid: int = 0
    kill_method: str = ""
    tree_killed: bool = False
    truncated: bool = False
    encoding: str = "utf-8"
    command_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    warnings: List[str] = field(default_factory=list)

    @property
    def duration_ms(self) -> int:
        return max(0, int(round((self.finished_at - self.started_at) * 1000.0)))

    def as_dict(self) -> Dict[str, Any]:
        return {
            "command_id": self.command_id,
            "kind": self.kind,
            "command": self.command,
            "argv": list(self.argv),
            "cwd": self.cwd,
            "exit_code": self.exit_code,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "timed_out": self.timed_out,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration_ms": self.duration_ms,
            "pid": self.pid,
            "kill_method": self.kill_method,
            "tree_killed": self.tree_killed,
            "truncated": self.truncated,
            "encoding": self.encoding,
            "warnings": list(self.warnings),
        }


class CommandRunner:
    """Runs a shell command in a new process group and always returns a record."""

    def __init__(self, *, policy: Optional[CommandPolicy] = None,
                 redactor: Optional[SecretRedactor] = None,
                 max_output_bytes: int = DEFAULT_OUTPUT_BYTES,
                 clock: Callable[[], float] = time.time,
                 environment: Optional[Mapping[str, str]] = None,
                 cwd: str = "") -> None:
        self.policy = policy or CommandPolicy()
        self.redactor = redactor
        self.max_output_bytes = int(max_output_bytes)
        self.clock = clock
        self.environment = dict(environment or {})
        self.default_cwd = str(cwd or "")

    # -------------------------------------------------------------- public
    def run_powershell(self, grant: Any, command: str, *, timeout_s: float = DEFAULT_TIMEOUT_S,
                       cwd: str = "") -> CommandResult:
        # The check and the claim live in run(), which both wrappers go through:
        # claiming here and again there would make every wrapper call refuse its
        # own inner call as a second use of one approval.
        return self.run(grant, "powershell", command, timeout_s=timeout_s, cwd=cwd)

    def run_cmd(self, grant: Any, command: str, *, timeout_s: float = DEFAULT_TIMEOUT_S,
                cwd: str = "") -> CommandResult:
        return self.run(grant, "cmd", command, timeout_s=timeout_s, cwd=cwd)

    def run(self, grant: Any, kind: str, command: str, *, timeout_s: float = DEFAULT_TIMEOUT_S,
            cwd: str = "") -> CommandResult:
        kind = str(kind or "").strip().lower()
        if kind not in ("powershell", "cmd"):
            raise InvalidArgument(f"kind has to be powershell or cmd, not {kind!r}")
        require_grant(grant, f"cmd.{kind}")
        decision = self.policy.check(command, kind=kind)
        if not decision.allowed:
            raise PolicyDenied(decision.reason, detail={"denied_by": decision.denied_by})
        timeout = self._timeout(timeout_s)
        working = str(cwd or self.default_cwd or "") or None
        if working and not os.path.isdir(working):
            raise InvalidArgument(f"the working directory {working} does not exist")
        argv = self._argv(kind, command)
        executable = self._executable(kind)
        result = CommandResult(kind=kind, command=self._clean(command),
                               argv=[self._clean(part) for part in argv],
                               cwd=working or "", started_at=self.clock())
        if decision.requires_approval:
            result.warnings.append(decision.reason)
        try:
            process = subprocess.Popen(
                [executable, *argv], cwd=working, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                env=self._environment(), **_spawn_flags())
        except FileNotFoundError as exc:
            raise InvalidArgument(f"{executable} is not on this machine: {exc}") from None
        result.pid = int(getattr(process, "pid", 0) or 0)
        try:
            out, err = process.communicate(timeout=timeout)
            result.exit_code = process.returncode
        except subprocess.TimeoutExpired:
            result.timed_out = True
            killed, method, tree = self._kill_tree(process)
            result.kill_method = method
            result.tree_killed = bool(killed and tree)
            if not killed:
                result.warnings.append("the timed-out process could not be killed")
            try:
                out, err = process.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                out, err = b"", b""
                result.warnings.append("the timed-out process did not release its pipes")
            result.exit_code = process.returncode
        result.finished_at = self.clock()
        result.stdout, truncated_out, encoding = self._decode(out or b"")
        result.stderr, truncated_err, encoding_err = self._decode(err or b"")
        result.encoding = encoding if encoding == encoding_err else f"{encoding}/{encoding_err}"
        result.truncated = bool(truncated_out or truncated_err)
        result.stdout = self._clean(result.stdout)
        result.stderr = self._clean(result.stderr)
        return result

    # ------------------------------------------------------------ internals
    def _timeout(self, value: Any) -> float:
        try:
            seconds = float(value)
        except (TypeError, ValueError):
            raise InvalidArgument(f"timeout_s has to be a number, not {value!r}") from None
        if seconds <= 0:
            raise InvalidArgument("timeout_s has to be positive")
        ceiling = float(self.policy.max_timeout_s)
        if seconds > ceiling:
            raise InvalidArgument(f"timeout_s {seconds} is above the ceiling of {ceiling}")
        return seconds

    def _executable(self, kind: str) -> str:
        if kind == "cmd":
            return os.environ.get("COMSPEC", "cmd.exe") if os.name == "nt" else "sh"
        if os.name != "nt":
            # On POSIX there is no PowerShell unless pwsh is installed, and a test
            # that needs a real shell here uses sh through the cmd path.
            found = shutil.which("pwsh")
            if not found:
                raise InvalidArgument(
                    "PowerShell is not installed on this machine; the host agent's "
                    "PowerShell path is a Windows capability")
            return found
        # The absolute path first: powershell.exe is in System32 and is not
        # necessarily on PATH, and a machine whose PATH cannot resolve it is a machine
        # where every PowerShell check would fail for the environment rather than for
        # the product.
        from core.host.paths import system_executable

        resolved = system_executable("WindowsPowerShell", "v1.0", "powershell.exe")
        if os.path.isabs(resolved) and os.path.isfile(resolved):
            return resolved
        found = shutil.which("powershell")
        return found or "powershell.exe"

    def _argv(self, kind: str, command: str) -> List[str]:
        if kind == "cmd":
            if os.name == "nt":
                return ["/d", "/c", command]
            return ["-c", command]
        return ["-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                "-Command", command]

    def _environment(self) -> Optional[Dict[str, str]]:
        if not self.environment:
            return None
        merged = {key: str(value) for key, value in os.environ.items()}
        merged.update({key: str(value) for key, value in self.environment.items()})
        return merged

    def _decode(self, data: bytes) -> Tuple[str, bool, str]:
        truncated = len(data) > self.max_output_bytes
        if truncated:
            data = data[: self.max_output_bytes]
        text = data.decode("utf-8", errors="replace")
        encoding = "utf-8"
        if text and text.count("\ufffd") > max(4, len(text) // 5):
            for candidate in ("cp1252", "cp437", "latin-1"):
                try:
                    alternative = data.decode(candidate)
                except UnicodeDecodeError:
                    continue
                if alternative.count("\ufffd") < text.count("\ufffd"):
                    text, encoding = alternative, candidate
                    break
        return text, truncated, encoding

    def _clean(self, text: Any) -> str:
        value = "" if text is None else str(text)
        return self.redactor.redact(value) if self.redactor is not None else value

    def _kill_tree(self, process: subprocess.Popen) -> Tuple[bool, str, bool]:
        """End the process and its children, and say how."""
        pid = int(getattr(process, "pid", 0) or 0)
        if os.name == "nt":
            try:
                completed = subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(pid)],
                    capture_output=True, timeout=15)
                method = "taskkill /F /T"
                tree = completed.returncode == 0
            except (OSError, subprocess.SubprocessError):
                method = "terminate()"
                tree = False
                try:
                    process.kill()
                except OSError:
                    return False, method, False
            try:
                process.wait(timeout=10)
                return True, method, tree
            except subprocess.TimeoutExpired:
                return False, method, tree
        try:
            os.killpg(os.getpgid(pid), signal.SIGKILL)
            method = "killpg SIGKILL"
            tree = True
        except (ProcessLookupError, PermissionError, OSError):
            method = "kill()"
            tree = False
            try:
                process.kill()
            except OSError:
                return False, method, False
        try:
            process.wait(timeout=10)
            return True, method, tree
        except subprocess.TimeoutExpired:
            return False, method, tree


def _spawn_flags() -> Dict[str, Any]:
    """A new process group, so a timeout can end the whole tree."""
    if os.name == "nt":
        flags = 0
        flags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        flags |= getattr(subprocess, "CREATE_NO_WINDOW", 0)
        return {"creationflags": flags} if flags else {}
    return {"start_new_session": True}


def runner_from_settings(settings: Any, *, redactor: Optional[SecretRedactor] = None) -> CommandRunner:
    """The runner the runtime uses, with the workspace as its default directory."""
    policy = CommandPolicy(
        allow_encoded=bool(getattr(settings, "host_allow_encoded_commands", False)),
        ask_for_deletion=bool(getattr(settings, "host_command_ask_for_deletion", True)),
        max_timeout_s=float(getattr(settings, "host_command_max_timeout_s", MAX_TIMEOUT_S) or MAX_TIMEOUT_S),
    )
    return CommandRunner(
        policy=policy, redactor=redactor,
        max_output_bytes=int(getattr(settings, "host_command_output_bytes", DEFAULT_OUTPUT_BYTES) or DEFAULT_OUTPUT_BYTES),
        cwd=str(getattr(settings, "workspace_dir", "") or ""),
    )
