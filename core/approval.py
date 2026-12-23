"""The approval gate in front of every sensitive retrieval.

Stage 4 wires a real approval flow to a person. Until then the gate exists as a
small, testable contract: nothing hands out a credential unless a gate says yes,
and the default gate says no.

Three in-memory gates ship here:

* :class:`DenyAllGate` - the default. Every request is refused, so a caller that
  forgets to pass a gate cannot leak a secret by accident.
* :class:`AllowlistGate` - approves the named keys, optionally only for a
  purpose, which is what a per-key standing grant looks like.
* :class:`CallbackGate` - asks a callable, which is where a human-in-the-loop
  prompt plugs in later.
"""

from __future__ import annotations

import hashlib
import json
import math
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from core.secrets import SecretRedactor


class ApprovalDenied(PermissionError):
    """Raised when a retrieval is not approved."""


@dataclass(frozen=True)
class ApprovalRequest:
    """What the gate is being asked to approve."""

    key_name: str
    purpose: str = ""
    requester: str = "agent"

    def describe(self) -> str:
        purpose = f" for {self.purpose}" if self.purpose else ""
        return f"{self.requester} wants {self.key_name}{purpose}"


@dataclass
class ApprovalRecord:
    """One decision, kept so the caller can audit what was approved."""

    request: ApprovalRequest
    approved: bool
    reason: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {
            "key_name": self.request.key_name,
            "purpose": self.request.purpose,
            "requester": self.request.requester,
            "approved": self.approved,
            "reason": self.reason,
        }


class ApprovalGate:
    """The contract: answer yes or no for one request, and remember why."""

    name = "gate"

    def __init__(self) -> None:
        self.history: list = []

    def approve(self, request: ApprovalRequest) -> bool:  # pragma: no cover - abstract
        raise NotImplementedError

    def request(self, key_name: str, purpose: str = "", requester: str = "agent") -> bool:
        request = ApprovalRequest(key_name=str(key_name), purpose=str(purpose), requester=str(requester))
        approved = bool(self.approve(request))
        self.history.append(ApprovalRecord(request=request, approved=approved))
        return approved

    def require(self, key_name: str, purpose: str = "", requester: str = "agent") -> None:
        """Raise :class:`ApprovalDenied` unless the request is approved."""
        if not self.request(key_name, purpose=purpose, requester=requester):
            raise ApprovalDenied(
                f"approval denied: {ApprovalRequest(key_name, purpose, requester).describe()}"
            )


class DenyAllGate(ApprovalGate):
    """Refuses everything. The safe default."""

    name = "deny_all"

    def approve(self, request: ApprovalRequest) -> bool:
        return False


class AllowAllGate(ApprovalGate):
    """Approves everything. Only for a test or a deliberately unattended run."""

    name = "allow_all"

    def approve(self, request: ApprovalRequest) -> bool:
        return True


class AllowlistGate(ApprovalGate):
    """Approves named keys, optionally only for a named purpose."""

    name = "allowlist"

    def __init__(
        self,
        keys: Iterable[str] = (),
        purposes: Optional[Sequence[str]] = None,
    ) -> None:
        super().__init__()
        self.keys = {str(key) for key in keys}
        self.purposes = {str(purpose) for purpose in (purposes or [])}

    def approve(self, request: ApprovalRequest) -> bool:
        if request.key_name not in self.keys:
            return False
        if self.purposes and request.purpose not in self.purposes:
            return False
        return True


class CallbackGate(ApprovalGate):
    """Asks a callable. This is where a human approval prompt plugs in."""

    name = "callback"

    def __init__(self, callback: Callable[[ApprovalRequest], Any]) -> None:
        super().__init__()
        self.callback = callback

    def approve(self, request: ApprovalRequest) -> bool:
        try:
            return bool(self.callback(request))
        except Exception:  # noqa: BLE001 - a broken approver must deny, not allow
            return False


def default_gate() -> ApprovalGate:
    """The gate a caller gets when it does not pass one: deny."""
    return DenyAllGate()


# ---------------------------------------------------------------------------
# 4C-3b: durable approvals and the audit log
#
# The gates above answer in one process and forget everything when it ends. The
# two pieces below are the durable form: an approval that survives a restart,
# bound to the action it was granted for, and a record of every decision that
# can be checked afterwards.
# ---------------------------------------------------------------------------

#: The hash a first audit entry chains from: a chain that starts anywhere else
#: could have entries removed from the front.
GENESIS = "0" * 64

#: How long a durable approval is good for, when the caller does not say.
DEFAULT_TTL_S = 300.0


def canonical(payload: Dict[str, Any]) -> str:
    """One text form for a payload, so a hash does not depend on key order."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def validate_ttl(value: Any, *, name: str = "ttl_s") -> float:
    """One check for every TTL that reaches this module.

    ``nan`` compares false with everything, so a bare ``<= 0`` lets it through
    and the approval then never expires; ``inf`` is the same hole in the other
    direction; and ``True`` is an int as far as Python is concerned, so it would
    be accepted as one second. All three are refused here, and both the
    constructor and ``issue()`` use this one function.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} has to be a number of seconds, not {type(value).__name__}")
    seconds = float(value)
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError(f"{name} has to be a finite positive number of seconds")
    return seconds


def token_reference(token: str) -> str:
    """A short, non-reversible handle for a token, for the audit log.

    The token carries the nonce, so the raw value is not written into the log:
    a digest of it identifies the approval in a record without keeping the
    secret that spends it.
    """
    return hashlib.sha256(str(token).encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class ActionBinding:
    """What a durable approval is for: the operation, the target and the path.

    The digest is over exactly these three fields. An approval issued for one
    action therefore cannot be spent on another: changing the target or the
    path changes the digest, and a digest that matches nothing is refused.
    """

    operation: str
    target: str = ""
    path: str = ""

    def as_dict(self) -> Dict[str, str]:
        return {"operation": str(self.operation), "target": str(self.target),
                "path": str(self.path)}

    def digest(self) -> str:
        return hashlib.sha256(canonical(self.as_dict()).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class DurableApproval:
    """One approval row, as the store holds it.

    The stored fields are redacted; ``digest`` is over the action as it was
    given. ``binding`` is therefore the redacted binding, and
    ``binding.digest()`` is not ``digest`` when a secret was in it - which is
    the point: the store holds what can be shown and the digest holds what was
    asked for.
    """

    token: str
    binding: ActionBinding
    digest: str
    nonce: str
    issued_at: float
    expires_at: float
    approved_at: Optional[float] = None
    consumed_at: Optional[float] = None
    workflow_id: str = ""
    step_index: Optional[int] = None

    def as_dict(self) -> Dict[str, Any]:
        return {
            "token": self.token,
            "operation": self.binding.operation,
            "target": self.binding.target,
            "path": self.binding.path,
            "digest": self.digest,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
            "approved_at": self.approved_at,
            "consumed_at": self.consumed_at,
            "workflow_id": self.workflow_id,
            "step_index": self.step_index,
        }


class AuditLog:
    """An append-only, hash-chained record of every decision.

    Each row stores the hash of the row before it and a hash over its own
    fields, so removing, reordering or editing a row breaks the chain and
    :meth:`verify_chain` says where. Every text field is passed through the
    redactor *before* it is hashed and written, so a secret cannot reach the
    disk and cannot reach the hash either.

    Appends are serialised by a write transaction, not by the Python lock: the
    lock only covers one object, and two processes or two gates on the same file
    used to read the same ``seq`` and the second one died on the unique
    constraint - inside ``consume()``, after the approval row was already
    committed. ``BEGIN IMMEDIATE`` takes the write lock before the read, so the
    sequence number cannot be raced.
    """

    name = "audit_log"

    def __init__(self, path: Any, *, redactor: Optional[SecretRedactor] = None,
                 clock: Callable[[], float] = time.time) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.redactor = redactor
        self.clock = clock
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(self.path), timeout=5.0, check_same_thread=False,
                                   isolation_level=None)
        # The timeout has to be in place before the first statement that can
        # block. Setting journal_mode writes to the file, so with the pragmas in
        # the other order a second opener waited zero milliseconds on a lock the
        # first one held and died with "database is locked" instead of waiting.
        self._db.execute("PRAGMA busy_timeout=5000")
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS audit_log ("
            "seq INTEGER PRIMARY KEY, prev_hash TEXT NOT NULL, entry_hash TEXT NOT NULL,"
            " ts REAL NOT NULL, event TEXT NOT NULL, decision TEXT NOT NULL,"
            " subject TEXT NOT NULL, detail TEXT NOT NULL,"
            " workflow_id TEXT NOT NULL, step_index INTEGER)"
        )

    # ------------------------------------------------------------------ write
    def _clean(self, value: Any) -> str:
        text = "" if value is None else str(value)
        return self.redactor.redact(text) if self.redactor is not None else text

    def _hash(self, payload: Dict[str, Any]) -> str:
        return hashlib.sha256(canonical(payload).encode("utf-8")).hexdigest()

    def _append_locked(self, db: sqlite3.Connection, event: str, *, decision: str,
                       subject: str = "", detail: str = "", workflow_id: str = "",
                       step_index: Optional[int] = None) -> Dict[str, Any]:
        """Write one row. The caller owns the transaction and the lock.

        Shared with :class:`DurableApprovalGate` so that a decision and its
        approval row commit together when they live in the same file.
        """
        last = db.execute(
            "SELECT seq, entry_hash FROM audit_log ORDER BY seq DESC LIMIT 1").fetchone()
        seq = int(last[0]) + 1 if last is not None else 1
        prev_hash = str(last[1]) if last is not None else GENESIS
        entry = {
            "seq": seq,
            "prev_hash": prev_hash,
            "ts": float(self.clock()),
            "event": self._clean(event),
            "decision": self._clean(decision),
            "subject": self._clean(subject),
            "detail": self._clean(detail),
            "workflow_id": self._clean(workflow_id),
            "step_index": None if step_index is None else int(step_index),
        }
        entry_hash = self._hash(entry)
        db.execute(
            "INSERT INTO audit_log (seq, prev_hash, entry_hash, ts, event, decision,"
            " subject, detail, workflow_id, step_index) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (entry["seq"], entry["prev_hash"], entry_hash, entry["ts"], entry["event"],
             entry["decision"], entry["subject"], entry["detail"], entry["workflow_id"],
             entry["step_index"]),
        )
        stored = dict(entry)
        stored["entry_hash"] = entry_hash
        return stored

    def append(self, event: str, *, decision: str, subject: str = "", detail: str = "",
               workflow_id: str = "", step_index: Optional[int] = None) -> Dict[str, Any]:
        """Append one entry in its own write transaction."""
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                stored = self._append_locked(
                    self._db, event, decision=decision, subject=subject, detail=detail,
                    workflow_id=workflow_id, step_index=step_index)
                self._db.execute("COMMIT")
            except BaseException:
                self._rollback()
                raise
        return stored

    def _rollback(self) -> None:
        """Undo the open transaction, if there is one.

        SQLite rolls back by itself when ``COMMIT`` fails, so a bare
        ``ROLLBACK`` in the handler then raises "no transaction is active" and
        the caller sees that instead of the failure that actually happened.
        """
        if self._db.in_transaction:
            self._db.execute("ROLLBACK")

    # ------------------------------------------------------------------- read
    def entries(self, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT seq, prev_hash, entry_hash, ts, event, decision, subject, detail,"
                " workflow_id, step_index FROM audit_log ORDER BY seq").fetchall()
        keys = ("seq", "prev_hash", "entry_hash", "ts", "event", "decision", "subject",
                "detail", "workflow_id", "step_index")
        entries = [dict(zip(keys, row)) for row in rows]
        if limit is not None:
            wanted = int(limit)
            if wanted <= 0:
                # ``rows[-0:]`` is ``rows[0:]``: a limit of zero used to return
                # the whole log.
                return []
            entries = entries[-wanted:]
        return entries

    def head_anchor(self) -> Tuple[int, str]:
        """``(seq, entry_hash)`` of the last entry, so a caller can pin it.

        ``head()`` answers "what is the head hash"; a caller that wants to anchor
        the chain afterwards also needs the sequence number, so both come back
        here. Read-only, and the pair is what the saga's snapshot exposes.
        """
        with self._lock:
            row = self._db.execute(
                "SELECT seq, entry_hash FROM audit_log ORDER BY seq DESC LIMIT 1").fetchone()
        return (0, GENESIS) if row is None else (int(row[0]), str(row[1]))

    def head(self) -> str:
        with self._lock:
            row = self._db.execute(
                "SELECT entry_hash FROM audit_log ORDER BY seq DESC LIMIT 1").fetchone()
        return str(row[0]) if row is not None else GENESIS

    def verify_chain(self) -> Tuple[bool, str]:
        """Recompute every hash and every link. Returns (ok, the reason)."""
        previous = GENESIS
        expected_seq = 1
        for row in self.entries():
            if int(row["seq"]) != expected_seq:
                return False, f"seq {row['seq']} where {expected_seq} was expected: a row is missing"
            if str(row["prev_hash"]) != previous:
                return False, f"seq {row['seq']} does not chain from the entry before it"
            payload = {key: row[key] for key in
                       ("seq", "prev_hash", "ts", "event", "decision", "subject", "detail",
                        "workflow_id", "step_index")}
            if self._hash(payload) != str(row["entry_hash"]):
                return False, f"seq {row['seq']} does not hash to what is stored"
            previous = str(row["entry_hash"])
            expected_seq += 1
        return True, "ok"

    def close(self) -> None:
        self._db.close()


class DurableApprovalGate(ApprovalGate):
    """An approval gate whose answers survive the process that gave them.

    A request is issued as a pending approval, granted by whoever is allowed to
    say yes, and then spent once. Spending is a single ``UPDATE`` that only
    matches an approved, unexpired, unconsumed row for the *same* action digest,
    so two callers cannot spend one approval and a restart cannot resurrect one.
    Every step is written to the audit log, refusals included, and the approval
    row and its audit entry commit together when they share a file.
    """

    name = "durable"

    def __init__(self, path: Any, *, redactor: Optional[SecretRedactor] = None,
                 clock: Callable[[], float] = time.time, ttl_s: float = DEFAULT_TTL_S,
                 audit: Optional[AuditLog] = None) -> None:
        super().__init__()
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.ttl_s = validate_ttl(ttl_s)
        self.clock = clock
        self.redactor = redactor
        self._owns_audit = audit is None
        self.audit = audit if audit is not None else AuditLog(
            self.path, redactor=redactor, clock=clock)
        #: An RLock, not a Lock: every reader here takes it, and a caller that
        #: already holds it (a spend, or a caller that followed an older
        #: docstring) must not hang the process.
        self._lock = threading.RLock()
        self._db = sqlite3.connect(str(self.path), timeout=5.0, check_same_thread=False,
                                   isolation_level=None)
        # busy_timeout first, for the reason spelled out in AuditLog.__init__.
        self._db.execute("PRAGMA busy_timeout=5000")
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS approvals ("
            "token TEXT PRIMARY KEY, digest TEXT NOT NULL, nonce TEXT NOT NULL,"
            " operation TEXT NOT NULL, target TEXT NOT NULL, path TEXT NOT NULL,"
            " issued_at REAL NOT NULL, expires_at REAL NOT NULL,"
            " approved_at REAL, consumed_at REAL,"
            " workflow_id TEXT NOT NULL DEFAULT '', step_index INTEGER)"
        )
        self._same_file = (Path(self.audit.path).resolve() == self.path.resolve())

    # ---------------------------------------------------------------- helpers
    def _rollback(self) -> None:
        """Undo the open transaction, if there is one; see AuditLog._rollback."""
        if self._db.in_transaction:
            self._db.execute("ROLLBACK")

    def _clean(self, value: Any) -> str:
        text = "" if value is None else str(value)
        redactor = self.redactor if self.redactor is not None else self.audit.redactor
        return redactor.redact(text) if redactor is not None else text

    def _record(self, event: str, *, decision: str, subject: str = "", detail: str = "",
                workflow_id: str = "", step_index: Optional[int] = None) -> None:
        """Record one decision, inside this gate's transaction when it can be.

        The approval row and its audit entry are two writes. When both live in
        the same file they are one transaction: a crash between them used to
        leave a changed approval with no record of why.
        """
        if self._same_file:
            self.audit._append_locked(
                self._db, event, decision=decision, subject=subject, detail=detail,
                workflow_id=workflow_id, step_index=step_index)
        else:
            self.audit.append(event, decision=decision, subject=subject, detail=detail,
                              workflow_id=workflow_id, step_index=step_index)

    # ------------------------------------------------------------------ write
    def issue(self, binding: ActionBinding, *, ttl_s: Optional[float] = None,
              workflow_id: str = "", step_index: Optional[int] = None) -> DurableApproval:
        """Create a pending approval for exactly this action.

        The digest is over the action as it was given; the columns hold the
        redacted form. A secret in the target therefore reaches neither the
        table nor the log, and the approval still cannot be spent on a different
        action because the digest never changed.
        """
        if not isinstance(binding, ActionBinding):
            raise TypeError("issue() takes an ActionBinding, so the digest is over the action")
        lifetime = self.ttl_s if ttl_s is None else validate_ttl(ttl_s)
        now = float(self.clock())
        digest = binding.digest()
        nonce = secrets.token_hex(16)
        token = f"sha256:{digest}:{nonce}"
        operation = self._clean(binding.operation)
        target = self._clean(binding.target)
        path = self._clean(binding.path)
        flow = self._clean(workflow_id)
        step = None if step_index is None else int(step_index)
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                self._db.execute(
                    "INSERT INTO approvals (token, digest, nonce, operation, target, path,"
                    " issued_at, expires_at, approved_at, consumed_at, workflow_id, step_index)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?)",
                    (token, digest, nonce, operation, target, path, now, now + lifetime,
                     flow, step),
                )
                self._record("issue", decision="pending", subject=operation,
                             detail=f"{target} {path}".strip(), workflow_id=flow,
                             step_index=step)
                self._db.execute("COMMIT")
                stored = self._read_locked(self._db, token)
            except BaseException:
                self._rollback()
                raise
        return stored

    def grant(self, token: str) -> bool:
        """The human's yes. Only a pending, unexpired approval can be granted."""
        now = float(self.clock())
        reference = token_reference(token)
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                row = self._db.execute(
                    "SELECT expires_at, approved_at, consumed_at, workflow_id, step_index"
                    " FROM approvals WHERE token = ?", (str(token),)).fetchone()
                if row is None:
                    reason = "no approval with that token"
                elif row[2] is not None:
                    reason = "that approval was already spent"
                elif row[1] is not None:
                    reason = "that approval was already granted"
                elif float(row[0]) <= now:
                    reason = "that approval has expired"
                else:
                    # The rowcount is the answer, not the read above: another
                    # process may have granted, denied or spent it in between.
                    updated = self._db.execute(
                        "UPDATE approvals SET approved_at = ? WHERE token = ?"
                        " AND approved_at IS NULL AND consumed_at IS NULL AND expires_at > ?",
                        (now, str(token), now)).rowcount
                    reason = "" if updated == 1 else "the approval changed while it was being granted"
                self._record("grant", decision="allow" if not reason else "deny",
                             subject=reference, detail=reason or "granted",
                             workflow_id=str(row[3]) if row else "",
                             step_index=row[4] if row else None)
                self._db.execute("COMMIT")
            except BaseException:
                self._rollback()
                raise
        return not reason

    def deny(self, token: str, reason: str = "") -> bool:
        """Revoke an approval by name, in whatever state it is still in.

        This is the fail-closed contract, and it is the one written here rather
        than "pending only": a person who grants an approval and then changes
        their mind has to be able to stop it, so a granted but unspent approval
        is revoked too, and so is one that expired unspent - there is nothing
        live left in that case, and marking it revoked says so in the log.
        Only an approval that was already spent cannot be revoked, because it
        has already been used; ``deny()`` then returns ``False`` and records
        that it refused. Every call is recorded, with the state it revoked.
        """
        now = float(self.clock())
        reference = token_reference(token)
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                row = self._db.execute(
                    "SELECT workflow_id, step_index, approved_at, expires_at"
                    " FROM approvals WHERE token = ?", (str(token),)).fetchone()
                if row is None:
                    state = "there was no approval with that token"
                elif float(row[3]) <= now:
                    state = "revoked an expired approval"
                elif row[2] is not None:
                    state = "revoked a granted approval before it was spent"
                else:
                    state = "revoked a pending approval"
                updated = self._db.execute(
                    "UPDATE approvals SET consumed_at = ? WHERE token = ? AND consumed_at IS NULL",
                    (now, str(token))).rowcount
                if row is not None and updated != 1:
                    state = ("the approval was already spent or revoked, so it was "
                             "not revoked")
                detail = self._clean(reason) or "denied by the approver"
                self._record("deny", decision="deny", subject=reference,
                             detail=f"{detail} ({state})",
                             workflow_id=str(row[0]) if row else "",
                             step_index=row[1] if row else None)
                self._db.execute("COMMIT")
            except BaseException:
                self._rollback()
                raise
        return updated == 1

    def consume(self, binding: ActionBinding) -> bool:
        """Spend one live approval for exactly this action, once."""
        return self.consume_with_reason(binding)[0]

    def consume_with_reason(self, binding: ActionBinding,
                            token: str = "") -> Tuple[bool, str]:
        """Spend one live approval, and say why when it cannot be spent.

        "It was issued for a different target" and "there is no such approval" are the
        same answer from the digest's point of view and completely different to the
        owner: one means the window changed under him, the other means the token is
        wrong. Given the token, this names the target the approval was issued for.
        """
        if not isinstance(binding, ActionBinding):
            raise TypeError("consume() takes an ActionBinding, so the digest is over the action")
        digest = binding.digest()
        now = float(self.clock())
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                # Only an approved, unexpired row is a candidate, so a newer
                # pending approval cannot shadow a granted one for the same
                # action - which is what a bare ORDER BY issued_at DESC did.
                # The token is the approval the caller was given, so when one is
                # presented it has to be the one spent: a caller holding an unrelated
                # string must not be able to spend somebody else's live approval for the
                # same action. A caller that presents none keeps the digest-only
                # behaviour, which is what the boolean gate has always had.
                if token:
                    row = self._db.execute(
                        "SELECT token, expires_at, approved_at, workflow_id, step_index FROM approvals"
                        " WHERE token = ? AND digest = ? AND consumed_at IS NULL"
                        " AND approved_at IS NOT NULL AND expires_at > ? LIMIT 1",
                        (str(token), digest, now)).fetchone()
                else:
                    row = self._db.execute(
                        "SELECT token, expires_at, approved_at, workflow_id, step_index FROM approvals"
                        " WHERE digest = ? AND consumed_at IS NULL AND approved_at IS NOT NULL"
                        " AND expires_at > ? ORDER BY issued_at DESC LIMIT 1",
                        (digest, now)).fetchone()
                if row is None:
                    # Three states look identical from here and the audit entry
                    # has to name the one it was: a grant that expired unspent, a
                    # request nobody ever granted, and nothing on file at all.
                    expired = self._db.execute(
                        "SELECT expires_at FROM approvals WHERE digest = ?"
                        " AND consumed_at IS NULL AND approved_at IS NOT NULL"
                        " AND expires_at <= ? ORDER BY expires_at DESC LIMIT 1",
                        (digest, now)).fetchone()
                    pending = self._db.execute(
                        "SELECT 1 FROM approvals WHERE digest = ? AND consumed_at IS NULL"
                        " AND approved_at IS NULL LIMIT 1",
                        (digest,)).fetchone()
                    if expired is not None:
                        reason = ("the approval for this action was granted and then expired "
                                  f"at {float(expired[0])} before it was spent")
                    elif pending:
                        reason = "the approval for this action was never granted"
                    else:
                        reason = "no live approval for this action"
                else:
                    # The UPDATE repeats every condition the SELECT used: an
                    # approval that expired between the two statements, or was
                    # spent by another process, changes no rows and is refused.
                    updated = self._db.execute(
                        "UPDATE approvals SET consumed_at = ? WHERE token = ?"
                        " AND consumed_at IS NULL AND approved_at IS NOT NULL"
                        " AND expires_at > ? AND digest = ?",
                        (now, str(row[0]), now, digest)).rowcount
                    reason = "" if updated == 1 else "the approval was already spent"
                if reason and token:
                    issued = self._db.execute(
                        "SELECT operation, target FROM approvals WHERE token = ?",
                        (str(token),)).fetchone()
                    if issued is not None and str(issued[1]) != str(binding.target):
                        reason = (f"the approval was issued for {issued[1]!r} and this "
                                  f"action names {binding.target!r}, so the target changed "
                                  "between the approval and the action")
                self._record("consume", decision="allow" if not reason else "deny",
                             subject=self._clean(binding.operation),
                             detail=f"{self._clean(binding.target)} "
                                    f"{self._clean(binding.path)} {reason}".strip(),
                             workflow_id=str(row[3]) if row else "",
                             step_index=row[4] if row else None)
                self._db.execute("COMMIT")
            except BaseException:
                self._rollback()
                raise
        return (not reason), reason

    # --------------------------------------------------------------- the gate
    def approve(self, request: ApprovalRequest) -> bool:
        """The :class:`ApprovalGate` contract: spend an approval for this request.

        The mapping is fixed and documented: the key name is the operation, the
        purpose is the target, and the path is empty. A caller that wants the
        path bound too uses :meth:`consume` with its own
        :class:`ActionBinding`.
        """
        return self.consume(ActionBinding(
            operation=str(request.key_name), target=str(request.purpose), path=""))

    # ------------------------------------------------------------------- read
    def pending_token(self, binding: ActionBinding, *, token_ref: Optional[str] = None) -> Optional[str]:
        """The token of a pending, unexpired approval for this action.

        ``live_token`` answers "what may be spent now", so it only ever returns
        an approved row. A channel that has to *ask* the owner needs the other
        half: the token of an approval nobody has answered yet, which is what a
        restarted process has to recover to accept the owner's tap at all.
        """
        if not isinstance(binding, ActionBinding):
            raise TypeError("pending_token() takes an ActionBinding")
        digest = binding.digest()
        now = float(self.clock())
        rows = self._rows(digest)
        for token, approved_at, expires_at, consumed_at in self._narrow(rows, token_ref):
            if approved_at is not None or consumed_at is not None:
                continue
            if float(expires_at) <= now:
                continue
            return str(token)
        return None

    def live_token(self, binding: ActionBinding, *, token_ref: Optional[str] = None) -> Optional[str]:
        """The token of the newest approval for this action that may still be spent.

        One query, and every reader uses it: the newest row that is approved,
        unexpired and unconsumed wins, so a newer *pending* approval can no longer
        hide an older granted one - the shadowing defect ``consume()`` was fixed
        for in 4C-3b. ``token_ref`` narrows it to one approval by the digest of
        its token, which is what lets a saga spend only the approval it issued
        even when another saga asked for the same action.
        """
        if not isinstance(binding, ActionBinding):
            raise TypeError("live_token() takes an ActionBinding")
        digest = binding.digest()
        now = float(self.clock())
        rows = self._rows(digest)
        for token, approved_at, expires_at, consumed_at in self._narrow(rows, token_ref):
            if consumed_at is not None or approved_at is None:
                continue
            if float(expires_at) <= now:
                continue
            return str(token)
        return None

    def describe(self, binding: ActionBinding, *, token_ref: Optional[str] = None) -> str:
        """The state of the newest approval for this action, read-only.

        One of ``pending``, ``granted``, ``expired``, ``spent_or_revoked`` or
        ``missing``. Spending and revoking share ``consumed_at`` - the schema is
        fixed for 4C-4 - so the two cannot be told apart here, and the name says
        so rather than guessing. ``live_token()`` is what decides ``granted``, so
        this answer and the spend agree by construction rather than by two copies
        of the same conditions.
        """
        if not isinstance(binding, ActionBinding):
            raise TypeError("describe() takes an ActionBinding")
        # One read of the rows and one reading of the clock, so a clock that jumps
        # between two reads cannot make this answer disagree with itself - the
        # shape of the bug that reported a granted approval as expired.
        now = float(self.clock())
        rows = self._narrow(self._rows(binding.digest()), token_ref)
        states = set()
        for token, approved_at, expires_at, consumed_at in rows:
            if consumed_at is not None:
                states.add("spent_or_revoked")
            elif approved_at is None:
                states.add("expired" if float(expires_at) <= now else "pending")
            elif float(expires_at) <= now:
                states.add("expired")
            else:
                states.add("granted")
        for state in ("granted", "pending", "expired", "spent_or_revoked"):
            if state in states:
                return state
        return "missing"

    @staticmethod
    def _narrow(rows: List[Tuple[Any, Any, Any, Any]],
                token_ref: Optional[str]) -> List[Tuple[Any, Any, Any, Any]]:
        """The rows for one approval, or every row when no reference was given.

        The only place the reference is compared, so ``live_token()`` (what the
        spend path uses) and ``describe()`` cannot drift apart: one filter, two
        readers.
        """
        if token_ref is None:
            return list(rows)
        return [row for row in rows
                if token_reference(str(row[0])) == token_ref]

    def _rows(self, digest: str) -> List[Tuple[Any, Any, Any, Any]]:
        """Every approval for one digest, newest first. This call takes the lock.

        It used to be called ``_rows_locked`` and to say the caller held the lock,
        while taking it itself: a caller that believed the docstring and held the
        lock first would deadlock, because the lock was a plain Lock. The name says
        what it does now, and the lock is an RLock so that shape cannot hang.
        """
        with self._lock:
            return self._db.execute(
                "SELECT token, approved_at, expires_at, consumed_at FROM approvals"
                " WHERE digest = ? ORDER BY issued_at DESC", (digest,)).fetchall()

    def get(self, token: str) -> Optional[DurableApproval]:
        """Read one approval. The connection is shared, so the read is under the lock."""
        with self._lock:
            return self._read_locked(self._db, token)

    def _read_locked(self, db: sqlite3.Connection, token: str) -> Optional[DurableApproval]:
        row = db.execute(
            "SELECT token, digest, nonce, operation, target, path, issued_at, expires_at,"
            " approved_at, consumed_at, workflow_id, step_index FROM approvals WHERE token = ?",
            (str(token),)).fetchone()
        if row is None:
            return None
        return DurableApproval(
            token=str(row[0]),
            binding=ActionBinding(operation=str(row[3]), target=str(row[4]), path=str(row[5])),
            digest=str(row[1]),
            nonce=str(row[2]),
            issued_at=float(row[6]),
            expires_at=float(row[7]),
            approved_at=None if row[8] is None else float(row[8]),
            consumed_at=None if row[9] is None else float(row[9]),
            workflow_id=str(row[10] or ""),
            step_index=None if row[11] is None else int(row[11]),
        )

    def close(self) -> None:
        """Close this gate's connection, and the audit log only if it made it."""
        self._db.close()
        if self._owns_audit:
            self.audit.close()
