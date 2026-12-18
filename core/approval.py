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
    """One approval row, as the store holds it."""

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
    """

    name = "audit_log"

    def __init__(self, path: Any, *, redactor: Optional[SecretRedactor] = None,
                 clock: Callable[[], float] = time.time) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.redactor = redactor
        self.clock = clock
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(self.path), timeout=5.0, check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS audit_log ("
            "seq INTEGER PRIMARY KEY, prev_hash TEXT NOT NULL, entry_hash TEXT NOT NULL,"
            " ts REAL NOT NULL, event TEXT NOT NULL, decision TEXT NOT NULL,"
            " subject TEXT NOT NULL, detail TEXT NOT NULL,"
            " workflow_id TEXT NOT NULL, step_index INTEGER)"
        )
        self._db.commit()

    # ------------------------------------------------------------------ write
    def _clean(self, value: Any) -> str:
        text = "" if value is None else str(value)
        return self.redactor.redact(text) if self.redactor is not None else text

    def _hash(self, payload: Dict[str, Any]) -> str:
        return hashlib.sha256(canonical(payload).encode("utf-8")).hexdigest()

    def append(self, event: str, *, decision: str, subject: str = "", detail: str = "",
               workflow_id: str = "", step_index: Optional[int] = None) -> Dict[str, Any]:
        """Append one entry and return it, with the hashes it was stored under."""
        with self._lock:
            last = self._db.execute(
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
            self._db.execute(
                "INSERT INTO audit_log (seq, prev_hash, entry_hash, ts, event, decision,"
                " subject, detail, workflow_id, step_index) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (entry["seq"], entry["prev_hash"], entry_hash, entry["ts"], entry["event"],
                 entry["decision"], entry["subject"], entry["detail"], entry["workflow_id"],
                 entry["step_index"]),
            )
            self._db.commit()
        stored = dict(entry)
        stored["entry_hash"] = entry_hash
        return stored

    # ------------------------------------------------------------------- read
    def entries(self, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        sql = ("SELECT seq, prev_hash, entry_hash, ts, event, decision, subject, detail,"
               " workflow_id, step_index FROM audit_log ORDER BY seq")
        rows = self._db.execute(sql).fetchall()
        if limit is not None:
            rows = rows[-int(limit):]
        keys = ("seq", "prev_hash", "entry_hash", "ts", "event", "decision", "subject",
                "detail", "workflow_id", "step_index")
        return [dict(zip(keys, row)) for row in rows]

    def head(self) -> str:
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
    Every step is written to the audit log, refusals included.
    """

    name = "durable"

    def __init__(self, path: Any, *, redactor: Optional[SecretRedactor] = None,
                 clock: Callable[[], float] = time.time, ttl_s: float = DEFAULT_TTL_S,
                 audit: Optional[AuditLog] = None) -> None:
        super().__init__()
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if (isinstance(ttl_s, bool) or not isinstance(ttl_s, (int, float))
                or not math.isfinite(float(ttl_s)) or float(ttl_s) <= 0):
            raise ValueError("ttl_s has to be a positive number of seconds")
        self.ttl_s = float(ttl_s)
        self.clock = clock
        self.redactor = redactor
        self.audit = audit if audit is not None else AuditLog(
            self.path, redactor=redactor, clock=clock)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(self.path), timeout=5.0, check_same_thread=False)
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
        self._db.commit()

    # ------------------------------------------------------------------ write
    def issue(self, binding: ActionBinding, *, ttl_s: Optional[float] = None,
              workflow_id: str = "", step_index: Optional[int] = None) -> DurableApproval:
        """Create a pending approval for exactly this action."""
        if not isinstance(binding, ActionBinding):
            raise TypeError("issue() takes an ActionBinding, so the digest is over the action")
        lifetime = self.ttl_s if ttl_s is None else float(ttl_s)
        if lifetime <= 0:
            raise ValueError("ttl_s has to be a positive number of seconds")
        now = float(self.clock())
        digest = binding.digest()
        nonce = secrets.token_hex(16)
        token = f"sha256:{digest}:{nonce}"
        with self._lock:
            self._db.execute(
                "INSERT INTO approvals (token, digest, nonce, operation, target, path,"
                " issued_at, expires_at, approved_at, consumed_at, workflow_id, step_index)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?)",
                (token, digest, nonce, binding.operation, binding.target, binding.path,
                 now, now + lifetime, str(workflow_id),
                 None if step_index is None else int(step_index)),
            )
            self._db.commit()
        self.audit.append("issue", decision="pending", subject=binding.operation,
                          detail=f"{binding.target} {binding.path}".strip(), workflow_id=workflow_id,
                          step_index=step_index)
        return self.get(token)

    def grant(self, token: str) -> bool:
        """The human's yes. Only a pending, unexpired approval can be granted."""
        now = float(self.clock())
        with self._lock:
            row = self._db.execute(
                "SELECT expires_at, approved_at, consumed_at FROM approvals WHERE token = ?",
                (str(token),)).fetchone()
            if row is None:
                reason = "no approval with that token"
            elif row[2] is not None:
                reason = "that approval was already spent"
            elif row[1] is not None:
                reason = "that approval was already granted"
            elif float(row[0]) <= now:
                reason = "that approval has expired"
            else:
                self._db.execute(
                    "UPDATE approvals SET approved_at = ? WHERE token = ? AND approved_at IS NULL"
                    " AND consumed_at IS NULL", (now, str(token)))
                self._db.commit()
                reason = ""
        if reason:
            self.audit.append("grant", decision="deny", subject=str(token), detail=reason)
            return False
        self.audit.append("grant", decision="allow", subject=str(token), detail="granted")
        return True

    def deny(self, token: str, reason: str = "") -> bool:
        """Refuse a pending approval by name. Recorded like every other decision."""
        now = float(self.clock())
        with self._lock:
            updated = self._db.execute(
                "UPDATE approvals SET consumed_at = ? WHERE token = ? AND consumed_at IS NULL",
                (now, str(token))).rowcount
            self._db.commit()
        self.audit.append("deny", decision="deny", subject=str(token),
                          detail=reason or "denied by the approver")
        return updated == 1

    def consume(self, binding: ActionBinding) -> bool:
        """Spend one live approval for exactly this action, once."""
        if not isinstance(binding, ActionBinding):
            raise TypeError("consume() takes an ActionBinding, so the digest is over the action")
        digest = binding.digest()
        now = float(self.clock())
        with self._lock:
            row = self._db.execute(
                "SELECT token, expires_at, approved_at FROM approvals WHERE digest = ?"
                " AND consumed_at IS NULL ORDER BY issued_at DESC LIMIT 1", (digest,)).fetchone()
            if row is None:
                reason = "no live approval for this action"
            elif row[2] is None:
                reason = "the approval for this action was never granted"
            elif float(row[1]) <= now:
                reason = "the approval for this action has expired"
            else:
                updated = self._db.execute(
                    "UPDATE approvals SET consumed_at = ? WHERE token = ? AND consumed_at IS NULL",
                    (now, str(row[0]))).rowcount
                self._db.commit()
                reason = "" if updated == 1 else "the approval was already spent"
        if reason:
            self.audit.append("consume", decision="deny", subject=binding.operation,
                              detail=f"{binding.target} {binding.path} {reason}".strip())
            return False
        self.audit.append("consume", decision="allow", subject=binding.operation,
                          detail=f"{binding.target} {binding.path}".strip())
        return True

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
    def get(self, token: str) -> Optional[DurableApproval]:
        row = self._db.execute(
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
        self._db.close()
        self.audit.close()
