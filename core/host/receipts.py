"""The record of what happened, written whether it worked or not.

Every host operation produces one :class:`ActionReceipt`. It is the thing the
brief asks for in section 11 (unique action id, requested operation, parameters,
risk, approval information, execution result, verification result, timestamps,
evidence references, error information) and the reason a caller can answer "what
did it do" without reading a log.

Six statuses, and the difference between them is the point:

``VERIFIED_SUCCESS``   the action ran and the expected state was observed.
``EXECUTED_UNVERIFIED`` the action ran and nothing could observe the result.
``FAILED``             the action did not run, or ran and reported failure.
``TIMED_OUT``          the action started and did not finish in its budget.
``DENIED``             policy refused it; nothing ran.
``APPROVAL_REQUIRED``  nothing ran because the owner has not said yes.

A receipt is never rewritten. :class:`ReceiptLog` appends one JSON object per
line, redacted on the way in, with a rotation cap so a long-running agent cannot
fill the disk with its own history. Reading it back gives the same objects, and
:meth:`ReceiptLog.verify` checks the file is still parseable end to end, because
a half-written line is how a receipt log becomes a liability.
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
try:  # pragma: no cover - the fallback is for a Python without zoneinfo data
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore[assignment]
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from core.secrets import SecretRedactor


#: The name of this receipt's shape. A reader that does not recognise it is holding
#: something else, and saying so is better than reading the fields it happens to know.
RECEIPT_SCHEMA = "sovereign-twin.host.receipt"

#: The version of that shape. Version 1 is every receipt written before this constant
#: existed: the same fields, with no declaration of them. Version 2 declares the field
#: set below and names the schema, and nothing else changed - so a Phase 2 reader can
#: tell which shape it holds instead of guessing, and a version it does not know can be
#: reported rather than half-read.
SCHEMA_VERSION = 2

#: What version 1 looked like to a reader: no declaration at all.
SCHEMA_VERSION_UNVERSIONED = 1

#: Every field a receipt carries, in the order ``as_dict`` writes them. A field added
#: without being declared here fails the schema test rather than appearing in the log
#: undocumented. The log line itself is written with sorted keys, because a diffable log
#: is worth more than the order - so this order is the dict's, not the file's.
RECEIPT_FIELDS: Tuple[str, ...] = (
    "schema", "schema_version",
    "action_id", "operation", "risk", "requester", "status",
    "parameters", "approval", "result", "verification", "evidence",
    "error", "warnings",
    "started_at", "finished_at", "duration_ms", "host",
    "timestamp_utc", "timestamp_local", "timezone",
    "project_id", "session_id", "agent_id",
    "gui", "application",
)

#: The fields a reader may rely on finding in any receipt it is given, whatever version
#: wrote it. Everything else is optional and has a declared default.
REQUIRED_FIELDS: Tuple[str, ...] = (
    "action_id", "operation", "status", "parameters", "result", "verification",
    "evidence", "warnings", "started_at", "finished_at", "duration_ms",
)


class Status:
    """The six outcomes, as constants, so a typo is a NameError and not a string."""

    VERIFIED_SUCCESS = "VERIFIED_SUCCESS"
    EXECUTED_UNVERIFIED = "EXECUTED_UNVERIFIED"
    FAILED = "FAILED"
    TIMED_OUT = "TIMED_OUT"
    DENIED = "DENIED"
    APPROVAL_REQUIRED = "APPROVAL_REQUIRED"

    #: The ones that mean "the thing the caller asked for happened".
    SUCCESS = (VERIFIED_SUCCESS, EXECUTED_UNVERIFIED)
    #: The ones that mean "nothing happened".
    NOTHING_RAN = (DENIED, APPROVAL_REQUIRED, FAILED)


def windows_zone_name() -> str:
    """The machine's own timezone key, asked of Windows rather than of a variable.

    ``TZ`` and ``/etc/localtime`` are POSIX ideas. On Windows the answer comes from
    ``GetDynamicTimeZoneInformation``, which is what the clock in the corner of the
    screen is set to: ``TimeZoneKeyName``, for example "Egypt Standard Time". An
    environment variable is not evidence of the machine's zone - it is a string a
    process can set - so it is never asked first on Windows.
    """
    import os

    if os.name != "nt":
        return ""
    try:
        import ctypes
        from ctypes import wintypes

        class SYSTEMTIME(ctypes.Structure):
            _fields_ = [("wYear", wintypes.WORD), ("wMonth", wintypes.WORD),
                        ("wDayOfWeek", wintypes.WORD), ("wDay", wintypes.WORD),
                        ("wHour", wintypes.WORD), ("wMinute", wintypes.WORD),
                        ("wSecond", wintypes.WORD), ("wMilliseconds", wintypes.WORD)]

        class DYNAMIC_TIME_ZONE_INFORMATION(ctypes.Structure):
            _fields_ = [("Bias", wintypes.LONG), ("StandardName", wintypes.WCHAR * 32),
                        ("StandardDate", SYSTEMTIME), ("StandardBias", wintypes.LONG),
                        ("DaylightName", wintypes.WCHAR * 32), ("DaylightDate", SYSTEMTIME),
                        ("DaylightBias", wintypes.LONG),
                        ("TimeZoneKeyName", wintypes.WCHAR * 128),
                        ("DynamicDaylightTimeDisabled", wintypes.BOOLEAN)]

        info = DYNAMIC_TIME_ZONE_INFORMATION()
        result = ctypes.windll.kernel32.GetDynamicTimeZoneInformation(ctypes.byref(info))
        if int(result) == 0xFFFFFFFF:
            return ""
        return str(info.TimeZoneKeyName or "").strip()
    except Exception:  # noqa: BLE001 - a machine without the API has no name to give
        return ""


def _posix_zone_name() -> str:
    """The zone this process runs in on a POSIX machine, or "" when it cannot be named."""
    import os

    name = os.environ.get("TZ", "")
    if name:
        return name
    try:
        from pathlib import Path

        link = Path("/etc/localtime")
        if link.is_symlink():
            target = str(link.resolve())
            if "zoneinfo/" in target:
                return target.split("zoneinfo/", 1)[1]
    except OSError:
        pass
    return ""


def local_zone(timezone_name: str = "",
               moment: "Any" = None) -> Tuple[str, str]:
    """The zone's name and this machine's local time in it, or ("", "") when unknown.

    The order is deliberate. A configured name wins, because a deployment that says
    which zone it is in is the authority on its own timezone. On Windows the machine
    is asked, and the local wall clock comes from the operating system, which is the
    only thing that knows about daylight saving for that moment. On POSIX the zone
    comes from ``TZ`` or ``/etc/localtime``.

    ``moment`` is the instant to show, not "now": the receipt's own start. Passing
    nothing shows the current time, which is right for a caller asking what the
    machine's zone is and wrong for a receipt, whose two clocks have to be the same
    instant. A receipt stamped two hours after its action must say so in both fields.

    What it does not do: fall back to UTC and call it local. A receipt that says
    ``timezone: UTC`` on a machine in Cairo is a wrong fact that looks right, and a
    memory service reading it has no way to tell. When the zone cannot be named, the
    name and the local time are both empty and the receipt says so in a warning.
    """
    from datetime import datetime, timezone as _timezone

    if moment is None:
        moment = datetime.now(_timezone.utc)
    if timezone_name:
        try:
            zone = ZoneInfo(timezone_name)
        except Exception:  # noqa: BLE001 - a name that does not resolve is not a zone
            return "", ""
        return timezone_name, moment.astimezone(zone).isoformat(timespec="seconds")
    import os

    if os.name == "nt":
        name = windows_zone_name()
        if name:
            # The operating system converts, so daylight saving is its business and
            # the offset is the one the machine is actually on.
            return name, moment.astimezone().isoformat(timespec="seconds")
    name = _posix_zone_name()
    if name:
        try:
            zone = ZoneInfo(name)
        except Exception:  # noqa: BLE001
            return "", ""
        return name, moment.astimezone(zone).isoformat(timespec="seconds")
    return "", ""


def _local_zone_name() -> str:
    """The zone name for this machine, or "" when it cannot be determined."""
    return local_zone()[0]


@dataclass(frozen=True)
class Check:
    """One verification step and its answer."""

    name: str
    ok: bool
    detail: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {"name": self.name, "ok": bool(self.ok), "detail": self.detail}


@dataclass
class ActionReceipt:
    """One action, from the request to the verified outcome."""

    operation: str
    risk: str = ""
    parameters: Dict[str, Any] = field(default_factory=dict)
    status: str = Status.FAILED
    requester: str = "agent"
    action_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    approval: Dict[str, Any] = field(default_factory=dict)
    result: Dict[str, Any] = field(default_factory=dict)
    checks: List[Check] = field(default_factory=list)
    evidence: List[str] = field(default_factory=list)
    error: Optional[Dict[str, Any]] = None
    warnings: List[str] = field(default_factory=list)
    started_at: float = 0.0
    finished_at: float = 0.0
    host: str = ""
    # --- the durable event metadata a memory service will read -----------------
    # These sit alongside the epoch fields, never in place of them: a receipt
    # written before this existed still parses, and one written after it says when
    # it happened in a form a reader does not have to guess a timezone for.
    timestamp_utc: str = ""
    timestamp_local: str = ""
    timezone: str = ""
    project_id: str = ""
    session_id: str = ""
    agent_id: str = ""
    #: What the input was aimed at, when the action was input: the window, the
    #: control, whether the inspection succeeded, and why it was graded as it was.
    gui: Dict[str, Any] = field(default_factory=dict)
    #: Which application the action belonged to, as the approval bound it: the window,
    #: its process, its class and its title. A workflow that switches applications
    #: leaves one of these per action, so a reader can see which app each keystroke hit
    #: instead of reconstructing it from a handle number that Windows recycles.
    application: Dict[str, Any] = field(default_factory=dict)

    def stamp(self, *, clock: Callable[[], float] = time.time,
              timezone_name: str = "") -> None:
        """Fill the wall-clock fields from ``started_at`` and one timezone."""
        started = float(self.started_at or clock())
        moment = datetime.fromtimestamp(started, tz=timezone.utc)
        self.timestamp_utc = moment.isoformat(timespec="seconds").replace("+00:00", "Z")
        # The local fields are the machine's local time and its zone name, or they
        # are empty and the receipt says why. Never UTC wearing a local label.
        name, local = local_zone(timezone_name, moment)
        self.timezone = name
        self.timestamp_local = local
        if not local:
            self.warnings.append(
                "the local time zone could not be determined on this machine, so "
                "timestamp_local and timezone are empty; timestamp_utc is unaffected")

    # ------------------------------------------------------------ helpers
    @property
    def duration_ms(self) -> int:
        if not self.started_at or not self.finished_at:
            return 0
        return max(0, int(round((self.finished_at - self.started_at) * 1000.0)))

    @property
    def verified(self) -> bool:
        return self.status == Status.VERIFIED_SUCCESS and all(check.ok for check in self.checks)

    def add_check(self, name: str, ok: bool, detail: str = "") -> None:
        self.checks.append(Check(name=str(name), ok=bool(ok), detail=str(detail)))

    def add_evidence(self, path: Any) -> None:
        text = str(path or "")
        if text and text not in self.evidence:
            self.evidence.append(text)

    def add_warning(self, text: str) -> None:
        value = str(text or "")
        if value and value not in self.warnings:
            self.warnings.append(value)

    def as_dict(self) -> Dict[str, Any]:
        return {
            # Named first, so a reader knows what it holds before it reads anything else.
            "schema": RECEIPT_SCHEMA,
            "schema_version": SCHEMA_VERSION,
            "action_id": self.action_id,
            "operation": self.operation,
            "risk": self.risk,
            "requester": self.requester,
            "status": self.status,
            "parameters": dict(self.parameters),
            "approval": dict(self.approval),
            "result": dict(self.result),
            "verification": {
                "verified": bool(self.verified),
                "checks": [check.as_dict() for check in self.checks],
            },
            "evidence": list(self.evidence),
            "error": dict(self.error) if self.error else None,
            "warnings": list(self.warnings),
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration_ms": self.duration_ms,
            "host": self.host,
            # The durable event metadata, additive: nothing above changed shape.
            "timestamp_utc": self.timestamp_utc,
            "timestamp_local": self.timestamp_local,
            "timezone": self.timezone,
            "project_id": self.project_id,
            "session_id": self.session_id,
            "agent_id": self.agent_id,
            # What an input action was aimed at, when it was input. Empty on every
            # other action, and on an input whose target could not be resolved.
            "gui": dict(self.gui),
            "application": dict(self.application),
        }


def _shell(*, with_defaults: bool) -> Dict[str, Any]:
    """Every declared field, with the required ones always explicitly unknown.

    A required field this reader has not been told is ``None``, never the default a fresh
    receipt would carry. ``None`` says "this receipt does not say"; a default says "the
    action failed" or "nothing happened", which are claims about the world that a missing
    key does not support.

    ``with_defaults`` fills the *optional* fields from a fresh receipt, which is right for a
    receipt that parsed: an older one simply did not have them. It is wrong for a payload
    that did not parse at all - a fresh receipt's ``requester: "agent"`` is a fabricated
    attribution on a line nothing recorded, so those come back ``None`` too.
    """
    defaults = ActionReceipt(operation="").as_dict()
    shell: Dict[str, Any] = {}
    for name in RECEIPT_FIELDS:
        if name in REQUIRED_FIELDS:
            shell[name] = None
        else:
            shell[name] = defaults.get(name) if with_defaults else None
    return shell


def normalise_receipt(payload: Dict[str, Any]) -> Dict[str, Any]:
    """One stored receipt, with its schema named, its version known and its gaps stated.

    A receipt written before the version existed is version 1: the same fields, no
    declaration. It is reported as version 1, not as version 2.

    What it does *not* do is fill a missing required field with a plausible default. A
    payload that never stated an outcome is not a failed action, and one that never
    recorded a result is not "nothing happened": both are receipts that do not say, and
    the difference matters to a durable record. The required fields are therefore always
    present as keys - so a reader may index them, as ``REQUIRED_FIELDS`` promises - and
    each one the payload did not carry is ``None`` and named in the warnings.

    Unknown keys are kept rather than dropped, so a receipt written by a newer writer
    survives a read here. A version or shape this code does not know is named rather than
    guessed at. And a payload that is not a receipt at all comes back with
    ``schema_version: None`` - no version, because there is none - so a reader comparing
    numbers cannot mistake it for a version it understands.
    """
    warnings: List[str] = []
    if not isinstance(payload, dict):
        merged = _shell(with_defaults=False)
        merged["schema"] = ""
        merged["schema_version"] = None
        warnings.append(f"not a receipt: {type(payload).__name__}")
        merged["warnings"] = warnings
        return merged
    if "unreadable" in payload:
        # ReceiptLog.read() puts a line it could not parse here. A reader that treated
        # that as an empty receipt would lose the fact that something in the log is
        # broken, which is worse than the broken line.
        merged = _shell(with_defaults=False)
        merged.update(payload)
        merged["schema"] = ""
        merged["schema_version"] = None
        warnings.append("a line in the log could not be parsed")
        warnings.extend(str(text) for text in (payload.get("warnings") or []))
        merged["warnings"] = warnings
        return merged
    merged = _shell(with_defaults=True)
    merged.update(payload)
    stated = payload.get("schema_version")
    merged["schema"] = str(payload.get("schema") or RECEIPT_SCHEMA)
    merged["schema_version"] = SCHEMA_VERSION_UNVERSIONED if stated is None else stated
    warnings.extend(str(text) for text in (payload.get("warnings") or []))
    absent = [name for name in REQUIRED_FIELDS if name not in payload]
    if absent:
        warnings.append("written without these required fields: " + ", ".join(absent))
    if merged["schema"] != RECEIPT_SCHEMA:
        warnings.append(f"a receipt of another shape: {merged['schema']!r}")
    elif not isinstance(merged["schema_version"], int) or merged["schema_version"] > SCHEMA_VERSION:
        warnings.append(
            f"written by a newer schema than this reader knows "
            f"({merged['schema_version']!r} > {SCHEMA_VERSION})")
    merged["warnings"] = warnings
    return merged


class ReceiptLog:
    """An append-only JSONL file of receipts, redacted, rotated at a size cap.

    Rotation keeps one previous file (``<name>.1``). A log that grows without a
    cap is a disk-full bug waiting for a long run; a log that keeps everything
    forever is a privacy problem. One rollover is enough to answer "what happened
    just before this".
    """

    def __init__(self, path: Any, *, redactor: Optional[SecretRedactor] = None,
                 clock: Callable[[], float] = time.time,
                 max_bytes: int = 8 * 1024 * 1024) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.redactor = redactor
        self.clock = clock
        self.max_bytes = int(max_bytes)
        self._lock = threading.Lock()
        self._count = self._count_lines()

    # -------------------------------------------------------------- write
    def _count_lines(self) -> int:
        if not self.path.exists():
            return 0
        try:
            with self.path.open("r", encoding="utf-8", errors="replace") as handle:
                return sum(1 for line in handle if line.strip())
        except OSError:
            return 0

    def append(self, receipt: ActionReceipt) -> Dict[str, Any]:
        """Write one receipt, redacted, and return what was written."""
        payload = receipt.as_dict()
        if self.redactor is not None:
            payload = self.redactor.redact_obj(payload)
        line = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        with self._lock:
            self._rotate_if_needed(len(line) + 1)
            with self.path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(line + "\n")
                handle.flush()
                try:
                    os.fsync(handle.fileno())
                except OSError:
                    # A filesystem that cannot fsync (a network share, some
                    # container overlays) must not turn a recorded action into a
                    # failed one. The line is written; the warning is the receipt's.
                    pass
            self._count += 1
        return payload

    def _rotate_if_needed(self, incoming: int) -> None:
        try:
            size = self.path.stat().st_size if self.path.exists() else 0
        except OSError:
            size = 0
        if size + incoming <= self.max_bytes:
            return
        backup = self.path.with_suffix(self.path.suffix + ".1")
        try:
            if backup.exists():
                backup.unlink()
            self.path.rename(backup)
            self._count = 0
        except OSError:
            # A rename that fails is not a reason to lose the new receipt: the
            # cap is a courtesy, the record is the requirement.
            pass

    # --------------------------------------------------------------- read
    def read(self, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        with self._lock:
            if not self.path.exists():
                return []
            entries: List[Dict[str, Any]] = []
            with self.path.open("r", encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    text = line.strip()
                    if not text:
                        continue
                    try:
                        entries.append(json.loads(text))
                    except json.JSONDecodeError:
                        entries.append({"unreadable": text[:200]})
            if limit is not None:
                wanted = int(limit)
                if wanted <= 0:
                    return []
                entries = entries[-wanted:]
            return entries

    def count(self) -> int:
        with self._lock:
            return self._count

    def verify(self) -> Dict[str, Any]:
        """Every line parses, and every line has the fields a receipt must have."""
        entries = self.read()
        required = ("action_id", "operation", "status", "verification")
        bad: List[int] = []
        for index, entry in enumerate(entries):
            if "unreadable" in entry or any(key not in entry for key in required):
                bad.append(index)
        return {"entries": len(entries), "unreadable": bad, "ok": not bad}
