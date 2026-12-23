"""Every operation the host agent exposes, and how dangerous it is.

One table, one source of truth. An operation that is not in :data:`OPERATIONS`
cannot be executed at all, so the way to add a capability is to write it down
with its risk, its parameters, what proves it worked, and whether this phase
implements it - not to add a branch somewhere that calls a Windows API.

The six grades are the ones the mission brief names, in its words:

``read_only``      screenshot capture, window enumeration, process inspection,
                   reading permitted files. Cannot change anything.
``low_risk``       creating files inside the workspace, opening approved
                   applications, basic UI navigation and input.
``moderate_risk``  editing existing project files, moving files, disruptive
                   window operations, running a command.
``destructive``    deleting files, bulk modification, closing an application
                   that may hold unsaved work, terminating a process.
``privileged``     elevation, registry, system configuration, service control,
                   disk and partition operations.
``sensitive``      credentials, authentication material, protected personal data.

Two fields carry the honesty the brief asks for:

``implemented`` is False for a capability this phase classifies but does not
build. Those are refused with a written reason instead of being absent from the
table, because an absent capability and a refused one look the same to a caller
and only one of them is a decision. The privilege and credential operations are
all False here: Phase 1 has no elevation path, no registry writer, no service
control, and no credential reader. Section 8 of the brief allows exactly this
("if a capability cannot be fully implemented ... document the exact
limitation"), and the capability matrix in the report repeats it.

``verification`` is the check that decides between ``EXECUTED_UNVERIFIED`` and
``VERIFIED_SUCCESS``. An operation with an empty string is one whose effect
cannot be observed from here, and the receipt says so rather than claiming a
verification it did not perform.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Tuple

#: The six grades, low to high. The order is what "at least this risk" means.
READ_ONLY = "read_only"
LOW_RISK = "low_risk"
MODERATE_RISK = "moderate_risk"
DESTRUCTIVE = "destructive"
PRIVILEGED = "privileged"
SENSITIVE = "sensitive"

RISK_ORDER: Dict[str, int] = {
    READ_ONLY: 0,
    LOW_RISK: 1,
    MODERATE_RISK: 2,
    DESTRUCTIVE: 3,
    PRIVILEGED: 4,
    SENSITIVE: 5,
}

#: The grades that always need the owner's yes, whatever the configuration says.
APPROVAL_ALWAYS: Tuple[str, ...] = (DESTRUCTIVE, PRIVILEGED, SENSITIVE)


def risk_at_least(risk: str, floor: str) -> bool:
    """True when ``risk`` is at or above ``floor``. Unknown names are an error."""
    if risk not in RISK_ORDER:
        raise ValueError(f"unknown risk grade {risk!r}")
    if floor not in RISK_ORDER:
        raise ValueError(f"unknown risk grade {floor!r}")
    return RISK_ORDER[risk] >= RISK_ORDER[floor]


@dataclass(frozen=True)
class Operation:
    """One capability: what it is called, what it costs, and how it is proved.

    ``target`` names the parameter that says what is acted on (a window handle, a
    pid, a path, a monitor). It is what a durable approval is bound to, so an
    approval granted for one window cannot be spent on another.

    ``paths`` names the parameters that are filesystem paths. Those go through
    the path policy before the operation runs, which is why no operation has to
    remember to check for itself.
    """

    name: str
    risk: str
    summary: str
    required: Tuple[str, ...] = ()
    optional: Tuple[str, ...] = ()
    target: str = ""
    paths: Tuple[str, ...] = ()
    implemented: bool = True
    idempotent: bool = False
    timeout_s: float = 30.0
    verification: str = ""

    def as_dict(self) -> Dict[str, object]:
        return {
            "operation": self.name,
            "risk": self.risk,
            "summary": self.summary,
            "required": list(self.required),
            "optional": list(self.optional),
            "target": self.target,
            "paths": list(self.paths),
            "implemented": self.implemented,
            "idempotent": self.idempotent,
            "timeout_s": self.timeout_s,
            "verification": self.verification,
        }


def _op(name: str, risk: str, summary: str, **kwargs: object) -> Operation:
    return Operation(name=name, risk=risk, summary=summary, **kwargs)  # type: ignore[arg-type]


#: The whole surface. Grouped the way the brief groups it.
_OPERATION_LIST: Tuple[Operation, ...] = (
    # ---------------------------------------------------------- perception
    _op("screen.capture", READ_ONLY,
        "Capture a monitor, the whole desktop, or one window to a PNG file.",
        required=("path",),
        optional=("monitor", "window", "region"),
        paths=("path",),
        idempotent=True,
        verification="the PNG exists, decodes, and its size matches the requested area"),
    _op("screen.monitors", READ_ONLY,
        "List the monitors, their rectangles and which one is primary.",
        idempotent=True,
        verification="the list is non-empty and every rectangle has a positive area"),
    _op("desktop.state", READ_ONLY,
        "One structured view of the desktop: monitors, windows, active window, and "
        "whether an interactive session is available.",
        idempotent=True,
        verification="the active window, when there is one, is in the window list"),
    _op("window.list", READ_ONLY,
        "Enumerate top-level windows with title, class, process and rectangle.",
        optional=("visible_only", "process_id", "title_contains"),
        idempotent=True,
        verification="every returned handle is still a window"),
    _op("window.active", READ_ONLY,
        "The foreground window and its metadata.",
        idempotent=True,
        verification="the handle matches a second read of the foreground window"),
    _op("window.inspect", READ_ONLY,
        "Structured interface inspection of one window: its Win32 child controls, "
        "and the UI Automation tree where the automation client is available.",
        required=("window",),
        optional=("max_depth", "source"),
        target="window",
        idempotent=True,
        verification="the window still exists and the node count is what was returned"),

    # ------------------------------------------------------------- input
    _op("mouse.move", LOW_RISK,
        "Move the pointer to a screen coordinate inside a monitor.",
        required=("x", "y"),
        target="x",
        verification="the pointer reads back at the requested coordinate"),
    _op("mouse.click", LOW_RISK,
        "Click, double-click or right-click at a screen coordinate.",
        required=("x", "y"),
        optional=("button", "double", "window"),
        target="x",
        verification="the pointer is at the coordinate and the click was delivered "
                     "to the window under it"),
    _op("mouse.scroll", LOW_RISK,
        "Turn the wheel at a screen coordinate.",
        required=("x", "y", "clicks"),
        target="x",
        verification="the pointer is at the coordinate before the wheel turns"),
    _op("mouse.drag", LOW_RISK,
        "Press, move and release between two screen coordinates.",
        required=("from_x", "from_y", "to_x", "to_y"),
        target="from_x",
        verification="the pointer ends at the destination"),
    _op("key.press", LOW_RISK,
        "Press and release one key, with optional modifiers.",
        required=("key",),
        optional=("modifiers", "window"),
        target="key",
        verification="the window that was asked for is still the foreground window "
                     "and the key was delivered to it"),
    # A hotkey is a program launcher: Win+R, then typing, runs anything the shell gate refuses without a yes.
    _op("key.hotkey", DESTRUCTIVE,
        "Press a key combination, modifiers held down together.",
        required=("keys",),
        optional=("window",),
        target="keys",
        verification="the combination was delivered with every modifier held"),
    # Typing into a window reaches whatever that window runs, a terminal included.
    _op("text.type", DESTRUCTIVE,
        "Type a string as keystrokes into the foreground window.",
        required=("text",),
        optional=("window", "interval_ms"),
        target="window",
        verification="the typed text is reported as delivered, and the count of "
                     "characters sent matches the string"),

    # ------------------------------------------------- windows and apps
    _op("window.focus", MODERATE_RISK,
        "Bring a window to the foreground and verify it is the active window.",
        required=("window",),
        target="window",
        verification="the foreground window reads back as the requested handle"),
    _op("window.minimize", LOW_RISK,
        "Minimize a window.",
        required=("window",),
        target="window",
        verification="the window reports minimized"),
    _op("window.maximize", LOW_RISK,
        "Maximize a window.",
        required=("window",),
        target="window",
        verification="the window reports maximized"),
    _op("window.restore", LOW_RISK,
        "Restore a minimized or maximized window.",
        required=("window",),
        target="window",
        verification="the window reports neither minimized nor maximized"),
    _op("window.move", MODERATE_RISK,
        "Move a window to a screen position.",
        required=("window", "x", "y"),
        target="window",
        verification="the window rectangle reads back at the requested position"),
    _op("window.resize", MODERATE_RISK,
        "Resize a window.",
        required=("window", "width", "height"),
        target="window",
        verification="the window rectangle reads back at the requested size"),
    _op("window.close", DESTRUCTIVE,
        "Ask a window to close, with a bounded wait and no silent force.",
        required=("window",),
        optional=("force", "timeout_s"),
        target="window",
        verification="the window is gone, or the receipt says it refused to close"),
    _op("app.list", READ_ONLY,
        "List running processes that own a visible window, with their windows.",
        optional=("visible_only",),
        idempotent=True,
        verification="every process id in the result is still running"),
    _op("app.launch", LOW_RISK,
        "Start an executable by validated path and controlled arguments.",
        required=("executable",),
        optional=("arguments", "cwd", "wait_for_window_s"),
        target="executable",
        paths=("executable", "cwd"),
        verification="the process exists after the launch, and its window was seen "
                     "when a window was requested"),
    _op("app.close", DESTRUCTIVE,
        "Close an application by asking its windows, then its process, with a wait.",
        required=("process_id",),
        optional=("force", "timeout_s"),
        target="process_id",
        verification="the process is gone, or the receipt says it is still running"),

    # ------------------------------------------------------- filesystem
    _op("fs.list", READ_ONLY,
        "List a directory with names, types, sizes and timestamps.",
        required=("path",),
        optional=("limit",),
        paths=("path",),
        idempotent=True,
        verification="the listing matches a second read of the directory"),
    _op("fs.stat", READ_ONLY,
        "Metadata for one path: type, size, timestamps, and a digest for a file.",
        required=("path",),
        paths=("path",),
        idempotent=True,
        verification="the size and digest are read from the file itself"),
    _op("fs.exists", READ_ONLY,
        "Whether a path exists, and what it is.",
        required=("path",),
        paths=("path",),
        idempotent=True,
        verification="the answer is the filesystem's own"),
    _op("fs.read", READ_ONLY,
        "Read a text file inside the workspace, with a byte cap.",
        required=("path",),
        optional=("max_bytes",),
        paths=("path",),
        idempotent=True,
        verification="the bytes read back hash to the digest in the result"),
    _op("fs.mkdir", LOW_RISK,
        "Create a directory inside the workspace.",
        required=("path",),
        optional=("parents",),
        paths=("path",),
        verification="the directory exists and is a directory"),
    _op("fs.write", MODERATE_RISK,
        "Write a text file inside the workspace, creating or replacing it.",
        required=("path", "content"),
        optional=("create_parents", "encoding"),
        paths=("path",),
        verification="the file exists and its digest equals the digest of the bytes sent"),
    _op("fs.append", MODERATE_RISK,
        "Append text to a file inside the workspace.",
        required=("path", "content"),
        paths=("path",),
        verification="the file grew by exactly the bytes appended and ends with them"),
    _op("fs.copy", MODERATE_RISK,
        "Copy a file or directory inside the workspace.",
        required=("source", "destination"),
        optional=("overwrite",),
        paths=("source", "destination"),
        target="source",
        verification="the destination exists and its digest equals the source's"),
    _op("fs.move", MODERATE_RISK,
        "Move or rename a file or directory inside the workspace.",
        required=("source", "destination"),
        optional=("overwrite",),
        paths=("source", "destination"),
        target="source",
        verification="the source is gone and the destination has the source's digest"),
    _op("fs.rename", MODERATE_RISK,
        "Rename a file inside the workspace.",
        required=("path", "name"),
        paths=("path",),
        target="path",
        verification="the old name is gone and the new one has the same digest"),
    _op("fs.delete", DESTRUCTIVE,
        "Delete a file, or a directory tree with an explicit flag.",
        required=("path",),
        optional=("recursive",),
        paths=("path",),
        verification="the path does not exist afterwards"),

    # --------------------------------------------------------- commands
    # A shell is not a moderate action. It deletes, writes anywhere and reads
    # credential material, and the only path parameter the policy can see is the
    # working directory, which is optional. It is graded destructive so every
    # command goes to the owner, and the refusal list in ``commands`` is a second
    # fence in front of it rather than the only one.
    _op("cmd.powershell", DESTRUCTIVE,
        "Run a PowerShell command or script with a timeout and a captured result.",
        required=("command",),
        optional=("timeout_s", "cwd", "shell"),
        target="command",
        paths=("cwd",),
        timeout_s=120.0,
        verification="the process exited, its output was captured, and its exit code "
                     "is the one in the receipt"),
    _op("cmd.cmd", DESTRUCTIVE,
        "Run a CMD command with a timeout and a captured result.",
        required=("command",),
        optional=("timeout_s", "cwd"),
        target="command",
        paths=("cwd",),
        timeout_s=120.0,
        verification="the process exited, its output was captured, and its exit code "
                     "is the one in the receipt"),

    # -------------------------------------------------------- processes
    _op("proc.list", READ_ONLY,
        "Enumerate processes with pid, name, parent and status.",
        optional=("name_contains",),
        idempotent=True,
        verification="every pid in the result is still running"),
    _op("proc.inspect", READ_ONLY,
        "One process: executable, parent, status, start time, memory.",
        required=("process_id",),
        target="process_id",
        idempotent=True,
        verification="the process is still running and its start time matches"),
    _op("proc.terminate", DESTRUCTIVE,
        "Terminate a process, with critical-process protection and a verified exit.",
        required=("process_id",),
        optional=("force", "timeout_s"),
        target="process_id",
        verification="the process is gone from a second read of the process list"),

    # -------------------------------- classified, refused, not implemented
    _op("cmd.elevated", PRIVILEGED,
        "Run a command with administrator elevation. Not implemented in Phase 1.",
        required=("command",),
        target="command",
        implemented=False,
        verification="the command runs in an elevated token and the token's integrity level reads back as high"),
    _op("registry.write", PRIVILEGED,
        "Write a registry value. Not implemented in Phase 1.",
        required=("key", "name", "value"),
        target="key",
        implemented=False,
        verification="the value reads back from the key with the data that was written"),
    _op("system.config", PRIVILEGED,
        "Change a system setting (power, security, network, time). Not implemented "
        "in Phase 1.",
        required=("setting", "value"),
        target="setting",
        implemented=False,
        verification="the setting reads back with the value that was requested"),
    _op("service.control", PRIVILEGED,
        "Start, stop or change a Windows service. Not implemented in Phase 1.",
        required=("service", "action"),
        target="service",
        implemented=False,
        verification="the service's state reads back as the state that was requested"),
    _op("disk.operate", PRIVILEGED,
        "Partition, format or repair a disk. Not implemented in Phase 1.",
        required=("device", "action"),
        target="device",
        implemented=False,
        verification="the volume's geometry and file system read back as the ones that were requested"),
    _op("credential.read", SENSITIVE,
        "Read credential material from disk or a store. Not implemented in Phase 1, "
        "and not planned to be reachable from this layer.",
        required=("path",),
        paths=("path",),
        target="path",
        implemented=False,
        verification="nothing: a read of credential material has no verification that makes it acceptable"),
)

#: The table itself, keyed by operation name.
OPERATIONS: Dict[str, Operation] = {op.name: op for op in _OPERATION_LIST}

#: Every operation name, sorted, for error messages and capability listings.
NAMES: Tuple[str, ...] = tuple(sorted(OPERATIONS))

#: The version of this table's shape. A later phase that stores or reasons about
#: operation names should read :func:`describe_table` and compare this number, rather
#: than assuming the names it saw once are the names it will see. Version 1 is the table
#: as Phase 1 shipped it: a name, a grade, the parameters, and whether it is implemented.
#: A new operation does not bump this - a changed or removed field does, because that is
#: what breaks a reader.
TABLE_VERSION = 1


def describe_table() -> Dict[str, Any]:
    """The table's version and its operations, for a caller that must not guess.

    Additive on purpose: a later phase reads ``version`` to decide whether it understands
    this table at all, and the operations carry what it needs to plan without importing
    the host agent's internals - a name, a grade, whether it runs today, and the
    parameters it takes. Nothing here reveals how any operation is implemented, and
    nothing here can be used to run one: dispatch goes through the agent, always.
    """
    return {
        "version": TABLE_VERSION,
        "operations": [
            {
                "name": operation.name,
                "risk": operation.risk,
                "summary": operation.summary,
                "required": list(operation.required),
                "optional": list(operation.optional),
                "target": operation.target,
                "implemented": bool(operation.implemented),
                "idempotent": bool(operation.idempotent),
            }
            for operation in (OPERATIONS[name] for name in NAMES)
        ],
    }


def get(name: str) -> Operation:
    """One operation, or an :class:`InvalidArgument` naming what is available."""
    from core.host.errors import InvalidArgument

    key = str(name or "").strip()
    if not key:
        raise InvalidArgument("an operation name is required")
    operation = OPERATIONS.get(key)
    if operation is None:
        close = [candidate for candidate in NAMES if candidate.split(".")[0] == key.split(".")[0]]
        hint = f"; that family has: {', '.join(close)}" if close else ""
        raise InvalidArgument(f"unknown operation {key!r}{hint}")
    return operation


def names_by_risk() -> Dict[str, List[str]]:
    """Every operation grouped by grade, for the capability matrix."""
    grouped: Dict[str, List[str]] = {}
    for operation in _OPERATION_LIST:
        grouped.setdefault(operation.risk, []).append(operation.name)
    return {grade: sorted(items) for grade, items in grouped.items()}


def unimplemented() -> List[str]:
    return sorted(op.name for op in _OPERATION_LIST if not op.implemented)


def iter_operations() -> Iterable[Operation]:
    return tuple(_OPERATION_LIST)
