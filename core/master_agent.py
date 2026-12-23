"""Phase 4D-1: one runtime for the saga, the approval gate and the audit log.

The 4C-4 saga already keeps its state, its approvals and its audit chain in one
SQLite file, and refuses a gate on another file or another clock. This module
turns that into the only way a 4D workflow is opened, and adds the two things a
long-running agent needs on top of it:

* an **anchor pin**: a small file outside the database that records the last
  audit ``(seq, hash)`` this host has seen, so a database that is rolled back,
  truncated or rewritten behind the runtime is refused instead of believed;
* a **spec registry**: the saga's name is what is stored in the database, so a
  fresh process can resume a workflow it did not create without a caller
  handing it the spec - and without guessing which steps a workflow had.

Honest limit, stated here and in the report: the pin lives on the same host as
the database. It detects an accidental rollback, a truncation or a rewritten
tail. It cannot detect a replacement of the host and the sidecar together, and
nothing here is notarisation.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Protocol, Tuple

from core.approval import (
    ActionBinding,
    AuditLog,
    DurableApprovalGate,
    token_reference,
)
from core.state_lock import StateLock
from core.saga import (
    SagaError,
    SagaOrchestrator,
    SagaSpec,
    SagaStore,
    SagaValidationError,
)
from core.secrets import SecretRedactor

#: The file the pin is written to, inside the state directory.
ANCHOR_FILENAME = "audit.anchor.json"

#: Context keys that would put a raw credential into the saga's own tables. The
#: check is on the key, not on the value: a value that looks like a secret is the
#: redactor's business, but a key that *asks* for one is a caller's mistake and is
#: refused before the saga is created.
FORBIDDEN_CONTEXT_KEYS = (
    "token",
    "secret",
    "password",
    "passwd",
    "api_key",
    "apikey",
    "access_token",
    "refresh_token",
    "private_key",
    "credential",
    "credentials",
    "authorization",
    "cookie",
    "session_key",
)


class RuntimeIntegrityError(SagaError):
    """The audit chain or the anchor pin does not match what was recorded."""


class CredentialInContext(SagaValidationError):
    """A caller tried to put a raw credential into a saga's initial context."""


@dataclass(frozen=True)
class AuditAnchor:
    """The last audit ``(seq, entry_hash)`` this host has seen."""

    seq: int
    entry_hash: str

    def as_dict(self) -> Dict[str, Any]:
        return {"seq": self.seq, "entry_hash": self.entry_hash}


class AuditAnchorStore:
    """An atomic sidecar file holding the audit head this host last saw.

    Written with a temporary file in the same directory, ``fsync`` and
    ``os.replace``, so a crash mid-write leaves the previous pin rather than a
    half-written one. ``advance`` is monotonic: a lower sequence never replaces a
    higher one, so a stale caller cannot walk the pin backwards.
    """

    def __init__(self, path: Any) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ read
    def read(self) -> Optional[AuditAnchor]:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        try:
            payload = json.loads(raw)
        except ValueError as exc:
            raise RuntimeIntegrityError(
                f"the audit anchor at {self.path} is not valid JSON: {exc}") from exc
        if not isinstance(payload, dict) or "seq" not in payload or "entry_hash" not in payload:
            raise RuntimeIntegrityError(
                f"the audit anchor at {self.path} is not a (seq, entry_hash) pair")
        if type(payload["seq"]) is not int:
            # Exactly an int: ``True`` is 1 and ``1.0`` is 1 to int(), and a
            # sequence that came back as either is a corrupt pin, not a sequence.
            raise RuntimeIntegrityError(
                f"the audit anchor at {self.path} has a sequence that is not an integer:"
                f" {payload['seq']!r}")
        seq = payload["seq"]
        if not isinstance(payload["entry_hash"], str):
            raise RuntimeIntegrityError(
                f"the audit anchor at {self.path} has a hash that is not a string")
        if seq < 0:
            raise RuntimeIntegrityError(
                f"the audit anchor at {self.path} has a negative sequence: {seq}")
        entry_hash = str(payload["entry_hash"]).strip()
        if not entry_hash:
            raise RuntimeIntegrityError(
                f"the audit anchor at {self.path} pins no hash, so it verifies nothing")
        return AuditAnchor(seq=seq, entry_hash=entry_hash)

    # ----------------------------------------------------------------- check
    def check(self, audit: AuditLog, head: Optional[Tuple[int, str]] = None) -> Optional[AuditAnchor]:
        """Verify the pin against the database. Returns the pin, or None if none exists.

        Three refusals, and each one is a different way for the log to be
        shorter or different than the host last saw: a pin ahead of the head
        (the tail was deleted), no entry at the pinned sequence (the log was
        truncated and renumbered), or a different hash there (the tail was
        rewritten).
        """
        pinned = self.read()
        if pinned is None:
            return None
        seq, head_hash = audit.head_anchor() if head is None else head
        if pinned.seq > seq:
            raise RuntimeIntegrityError(
                f"the audit log ends at {seq} but the anchor pins {pinned.seq}: entries were removed")
        if pinned.seq == 0:
            # A pin at genesis describes the genesis, not the head. Comparing it
            # with the head bricked a healthy runtime: pin at (0, genesis), crash
            # between the first audit commit and the pin write, reopen - and the
            # log is refused for having grown. Growth is legitimate here, and it
            # is verified the way a chain verifies anything: entry 1 must name the
            # pinned hash as its predecessor.
            if seq == 0:
                if pinned.entry_hash != str(head_hash):
                    raise RuntimeIntegrityError(
                        f"the anchor pins the empty log at {pinned.entry_hash} and the head is"
                        f" {head_hash}: the first entry was replaced")
                return pinned
            first = next((entry for entry in audit.entries() if int(entry["seq"]) == 1), None)
            if first is None:
                raise RuntimeIntegrityError(
                    f"the anchor pins the empty log at {pinned.entry_hash} and the log has no"
                    " first entry: the log was truncated and renumbered")
            predecessor = first.get("prev_hash")
            if str(predecessor) != pinned.entry_hash:
                raise RuntimeIntegrityError(
                    f"entry 1 chains from {predecessor!r} and the anchor pinned the empty log"
                    f" at {pinned.entry_hash}: the first entry was replaced")
            return pinned
        for entry in audit.entries():
            if int(entry["seq"]) != pinned.seq:
                continue
            if str(entry["entry_hash"]) != pinned.entry_hash:
                raise RuntimeIntegrityError(
                    f"audit entry {pinned.seq} has hash {entry['entry_hash']},"
                    f" the anchor pinned {pinned.entry_hash}: the log was rewritten")
            return pinned
        raise RuntimeIntegrityError(
            f"the anchor pins audit entry {pinned.seq} and the log has no such entry:"
            " the log was truncated and renumbered")
    # --------------------------------------------------------------- advance
    def advance(self, head: Tuple[int, str]) -> AuditAnchor:
        """Move the pin forward to ``head``. Never backwards."""
        seq, entry_hash = int(head[0]), str(head[1])
        with self._lock, self._exclusive():
            current = self.read()
            if current is not None and seq < current.seq:
                raise RuntimeIntegrityError(
                    f"refusing to move the audit anchor back from {current.seq} to {seq}")
            if current is not None and seq == current.seq:
                if current.entry_hash == entry_hash:
                    return current
                raise RuntimeIntegrityError(
                    f"audit entry {seq} is {entry_hash} and was pinned as"
                    f" {current.entry_hash}: the head was rewritten in place")
            anchor = AuditAnchor(seq=seq, entry_hash=entry_hash)
            self._write(anchor)
            return anchor

    @contextmanager
    def _exclusive(self):
        """One writer at a time across processes, where the platform allows it.

        Two processes - a CLI and the daemon - both advancing the pin could
        otherwise read the same value and let the lower one win. ``flock`` on a
        lock file beside the pin serialises them on POSIX. On a platform without
        ``fcntl`` this degrades to the in-process lock only, which is stated in
        the report rather than silently assumed away.
        """
        try:
            import fcntl
        except ImportError:  # pragma: no cover - Windows
            yield
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = self.path.with_suffix(self.path.suffix + ".lock")
        handle = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(handle, fcntl.LOCK_EX)
            yield
        finally:
            try:
                fcntl.flock(handle, fcntl.LOCK_UN)
            finally:
                os.close(handle)

    def _write(self, anchor: AuditAnchor) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(anchor.as_dict(), sort_keys=True).encode("utf-8")
        handle, temporary = tempfile.mkstemp(dir=str(self.path.parent), prefix=".anchor-")
        try:
            with os.fdopen(handle, "wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
            # Durability for the rename itself, which needs the directory's own
            # fsync - and only POSIX can open a directory at all. On Windows the
            # open raised PermissionError, which took down every MasterAgent.open()
            # there: the anchor could not be written even once.
            if os.name != "nt":
                directory = os.open(str(self.path.parent), os.O_RDONLY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
        except BaseException:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise


class SpecRegistry:
    """Every workflow this runtime knows, by the name the saga stores.

    Immutable by construction: the mapping is copied and wrapped read-only, so
    there is no method that adds, replaces or removes a spec after startup. A
    resume finds its spec here by the name in the database, and the
    orchestrator's own step-list validation still refuses a mismatch.
    """

    def __init__(self, specs: Mapping[str, SagaSpec]) -> None:
        if not isinstance(specs, Mapping):
            raise TypeError("SpecRegistry takes a mapping of name -> SagaSpec")
        copied: Dict[str, SagaSpec] = {}
        for name, spec in specs.items():
            if not isinstance(name, str) or not name.strip():
                raise SagaValidationError(f"a workflow name must be a non-empty string: {name!r}")
            if not isinstance(spec, SagaSpec):
                raise SagaValidationError(f"workflow {name!r} is not a SagaSpec")
            if spec.name != name:
                raise SagaValidationError(
                    f"workflow {name!r} carries the spec name {spec.name!r}:"
                    " the registry key and the spec must agree, or a resume looks up the wrong steps")
            copied[name] = spec
        if not copied:
            raise SagaValidationError("a registry with no workflows cannot run anything")
        self._specs: Mapping[str, SagaSpec] = MappingProxyType(copied)

    def get(self, name: str) -> SagaSpec:
        try:
            return self._specs[str(name)]
        except KeyError:
            raise SagaValidationError(
                f"no workflow named {name!r} is registered; this runtime knows"
                f" {sorted(self._specs)}") from None

    def names(self) -> Tuple[str, ...]:
        return tuple(sorted(self._specs))

    def __contains__(self, name: object) -> bool:
        return name in self._specs

    def __len__(self) -> int:
        return len(self._specs)

    def __iter__(self):
        return iter(self.names())


@dataclass
class Runtime:
    """The three stores, one file, one clock, one redactor."""

    path: Path
    store: SagaStore
    audit: AuditLog
    gate: DurableApprovalGate
    anchor: AuditAnchorStore
    clock: Callable[[], float]
    redactor: SecretRedactor

    def open_handles(self) -> list:
        """Which parts of this runtime still hold a live connection.

        Asked of the connection itself rather than of the attribute, because a
        closed sqlite3 connection object stays on its owner: the question is
        whether the file is still open, not whether a reference survives.
        """
        held = []
        for name in ("store", "audit", "gate"):
            db = getattr(getattr(self, name, None), "_db", None)
            if db is None:
                continue
            try:
                db.execute("SELECT 1")
            except Exception:  # noqa: BLE001 - a closed connection raises here
                continue
            held.append(name)
        return held

    def close(self) -> None:
        """Release every connection this runtime opened.

        The store, the audit log and the gate each hold their own handle on the
        same file. Closing only the store left the file open, which Linux hides
        (it unlinks an open file happily) and Windows does not: the state folder
        could not be removed while the process still held it.
        """
        for part in (self.store, getattr(self, "audit", None), getattr(self, "gate", None)):
            closer = getattr(part, "close", None)
            if callable(closer):
                try:
                    closer()
                except Exception:  # noqa: BLE001 - closing twice is not an error
                    pass


def build_runtime(state_dir: Any, *, clock: Callable[[], float] = time.time,
                  redactor: Optional[SecretRedactor] = None,
                  gate: Optional[DurableApprovalGate] = None,
                  audit: Optional[AuditLog] = None,
                  anchor_path: Any = None,
                  db_name: str = "saga.db") -> Runtime:
    """Build the one runtime a 4D workflow is allowed to use.

    Everything that decides whether an action may happen, what happened and what
    was recorded shares one resolved file, so the saga's transition, the
    approval's spend and the audit entry commit in one transaction. A separate
    file for any of the three is refused here rather than documented as a gap.
    """
    directory = Path(state_dir)
    directory.mkdir(parents=True, exist_ok=True)
    path = Path(os.path.realpath(directory / db_name))
    clean = redactor if redactor is not None else SecretRedactor({})

    if audit is not None and Path(audit.path).resolve() != path:
        raise SagaValidationError(
            "the audit log is on another file, so its entry could not join the saga's"
            " transaction: pass an audit log on the runtime's own file")
    if audit is not None and audit.clock != clock:
        raise SagaValidationError(
            "the audit log and the runtime must read one clock, or an entry is stamped"
            " from a clock the saga does not use")
    if gate is not None and Path(gate.path).resolve() != path:
        raise SagaValidationError(
            "the approval gate is on another file, so its spend could not join the"
            " runtime's transaction")
    if gate is not None and gate.clock != clock:
        raise SagaValidationError(
            "the approval gate and the runtime must read one clock")

    log = audit if audit is not None else AuditLog(path, redactor=clean, clock=clock)
    store = SagaStore(path, redactor=clean, audit=log, gate=gate, clock=clock)
    anchor = AuditAnchorStore(anchor_path if anchor_path is not None else directory / ANCHOR_FILENAME)
    return Runtime(path=path, store=store, audit=log, gate=store.gate, anchor=anchor,
                   clock=clock, redactor=clean)


class ApprovalChannel(Protocol):
    """Where an approval request is delivered. The token travels out of band."""

    def deliver_request(self, *, workflow_id: str, step_name: str, binding: ActionBinding,
                        expires_at: Optional[float], token_ref: str,
                        raw_token: str) -> None:  # pragma: no cover - protocol
        ...


class MasterAgent:
    """The only door a 4D workflow goes through.

    Every state-advancing call checks the audit chain and the pin before it runs
    and moves the pin afterwards, so the two cannot drift apart by forgetting.
    """

    def __init__(self, runtime: Runtime, *, registry: SpecRegistry,
                 approval_channel: Optional[ApprovalChannel] = None,
                 orchestrator: Optional[SagaOrchestrator] = None,
                 memory: Any = None,
                 recovery_after_s: float = 30.0) -> None:
        self.runtime = runtime
        self.registry = registry
        self.approval_channel = approval_channel
        #: Where a run leaves a trace that outlives it. Optional, because a test
        #: that only wants a saga should not have to open a database, and because a
        #: memory that is missing must never be the reason a workflow fails.
        self.memory = memory
        self.orchestrator = orchestrator if orchestrator is not None else SagaOrchestrator(
            runtime.store, clock=runtime.clock, recovery_after_s=recovery_after_s)

    # ------------------------------------------------------------------ open
    @classmethod
    def open(cls, state_dir: Any, *, specs: Mapping[str, SagaSpec],
             clock: Callable[[], float] = time.time,
             redactor: Optional[SecretRedactor] = None,
             vault: Any = None,
             approval_channel: Optional[ApprovalChannel] = None,
             memory: Any = None,
             anchor_path: Any = None,
             recovery_after_s: float = 30.0) -> "MasterAgent":
        clean = redactor if redactor is not None else SecretRedactor({})
        if vault is not None:
            _register_vault_secrets(vault, clean)
        # One writer per state directory: two processes on the same state can each
        # read a saga and each write it, leaving the second write describing a
        # state the first never saw. The lock is taken before the store is opened
        # and released by close(), and a caller that cannot take it is refused
        # rather than allowed to race.
        lock = StateLock(Path(state_dir))
        lock.acquire()
        try:
            runtime = build_runtime(state_dir, clock=clock, redactor=clean,
                                    anchor_path=anchor_path)
        except BaseException:
            lock.release()
            raise
        try:
            agent = cls(runtime, registry=SpecRegistry(specs),
                        approval_channel=approval_channel, memory=memory,
                        recovery_after_s=recovery_after_s)
            agent.state_lock = lock
            agent.verify_integrity()
            # The crash window between a state change and the pin write leaves the
            # pin behind. Opening is the one moment that lag can be closed without
            # guessing: the chain is verified first, so a pin that is simply old is
            # moved and a chain that does not verify is still refused.
            agent.anchor_reconciliation = agent.reconcile_anchor()
        except BaseException:
            # A refused open must not leave three SQLite connections behind: the
            # next process would meet a locked file and read it as corruption.
            runtime.close()
            lock.release()
            raise
        return agent

    def close(self) -> None:
        self.runtime.close()
        lock = getattr(self, "state_lock", None)
        if lock is not None:
            lock.release()
            self.state_lock = None

    def __enter__(self) -> "MasterAgent":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()

    # ------------------------------------------------------------- integrity
    def verify_integrity(self) -> Dict[str, Any]:
        """Verify the chain and the pin. Raises rather than returning "probably"."""
        ok, reason = self.runtime.audit.verify_chain()
        if not ok:
            raise RuntimeIntegrityError(f"the audit chain does not verify: {reason}")
        head = self.runtime.audit.head_anchor()
        pinned = self.runtime.anchor.check(self.runtime.audit, head)
        return {
            "ok": True,
            "chain": {"ok": True, "reason": reason},
            "head": {"seq": head[0], "entry_hash": head[1]},
            "anchor": pinned.as_dict() if pinned is not None else None,
            "anchor_reconciliation": getattr(self, "anchor_reconciliation", None),
        }

    def reconcile_anchor(self) -> Dict[str, Any]:
        """Bring a lagging pin up to the head, or refuse and say why.

        The pin is advanced after each state change, in a write of its own, so a
        crash between the database commit and that write leaves it one or more
        steps behind. That is safe - the pin still verifies - but it is a lag, and
        leaving it there means the next crash has more to lose. On open the pin is
        checked first, exactly as a write would check it, so a tampered chain is
        refused rather than papered over by advancing; only a pin that verifies
        and is simply behind gets moved.
        """
        ok, reason = self.runtime.audit.verify_chain()
        if not ok:
            raise RuntimeIntegrityError(f"the audit chain does not verify: {reason}")
        head = self.runtime.audit.head_anchor()
        pinned = self.runtime.anchor.check(self.runtime.audit, head)
        if pinned is None:
            advanced = self.runtime.anchor.advance(head)
            return {"reconciled": True, "from": None, "to": advanced.as_dict(),
                    "steps": int(head[0]), "reason": "no pin existed"}
        if pinned.seq < int(head[0]):
            advanced = self.runtime.anchor.advance(head)
            return {"reconciled": True, "from": pinned.as_dict(), "to": advanced.as_dict(),
                    "steps": int(head[0]) - pinned.seq, "reason": "the pin was behind the chain"}
        return {"reconciled": False, "from": pinned.as_dict(), "to": pinned.as_dict(),
                "steps": 0, "reason": "the pin is at the head"}

    def _before(self) -> Tuple[int, str]:
        self.verify_integrity()
        return self.runtime.audit.head_anchor()

    def _after(self) -> Dict[str, Any]:
        head = self.runtime.audit.head_anchor()
        self.runtime.anchor.advance(head)
        return {"seq": head[0], "entry_hash": head[1]}

    # ----------------------------------------------------------------- write
    def submit(self, spec_name: str, workflow_id: str, initial_context: Dict[str, Any]) -> Dict[str, Any]:
        spec = self.registry.get(spec_name)
        _refuse_credentials(initial_context)
        self._before()
        snapshot = self.orchestrator.create(workflow_id, spec, dict(initial_context or {}))
        self._after()
        # No project tag: a saga does not know which project the operator is in,
        # and inventing one here is what made its rows invisible to a reader whose
        # project was named something else. The spec name is already the detail.
        self._remember("saga", workflow_id, "created", detail=spec_name,
                       workflow_id=workflow_id)
        return self._public(snapshot)

    def run_or_resume(self, workflow_id: str, *, include_token: bool = False) -> Dict[str, Any]:
        spec = self._spec_for(workflow_id)
        self._before()
        # The token is asked for here whatever the caller wanted, because the
        # approval channel is handed it; _deliver is what keeps it out of the
        # returned view unless include_token asked for it.
        snapshot = self.orchestrator.resume(workflow_id, spec, include_token=True)
        self._after()
        view = self._deliver(snapshot, spec, include_token=include_token)
        self._remember("saga", workflow_id, str(view.get("status") or ""),
                       detail=f"step {view.get('current_step_index', '')}",
                       workflow_id=workflow_id)
        return view

    def resolve_manual(self, workflow_id: str, step_index: int, outcome: str, note: str = "") -> Dict[str, Any]:
        spec = self._spec_for(workflow_id)
        self._before()
        snapshot = self.orchestrator.resolve_manual(workflow_id, step_index, outcome, note, spec)
        self._after()
        return self._public(snapshot)

    def cancel(self, workflow_id: str, *, reason: str = "",
               requester: str = "owner") -> Dict[str, Any]:
        """Stop a saga from the dispatcher, and hand back what it had already done.

        Cancellation reaches the store through here so the runtime's own before/after
        checks run - the audit anchor is advanced and the operator's log gets the
        entry - instead of a caller reaching into the orchestrator behind the runtime's
        back. The snapshot is the public one: the raw approval token is not in it.
        """
        self._before()
        snapshot = self.orchestrator.cancel(workflow_id, reason=reason,
                                            requester=requester)
        self._after()
        self._remember("saga", workflow_id, str(snapshot.get("status") or ""),
                       detail=f"cancelled: {reason}".strip(), workflow_id=workflow_id)
        return self._public(snapshot)

    def retry_compensation(self, workflow_id: str) -> Dict[str, Any]:
        spec = self._spec_for(workflow_id)
        self._before()
        snapshot = self.orchestrator.retry_compensation(workflow_id, spec)
        self._after()
        return self._public(snapshot)

    def approve_by_token(self, token: str) -> bool:
        self._before()
        granted = self.runtime.gate.grant(token)
        self._after()
        self._remember("approval", token_reference(token), "granted" if granted else "refused")
        return granted

    def deny_by_token(self, token: str, reason: str = "") -> bool:
        self._before()
        denied = self.runtime.gate.deny(token, reason)
        self._after()
        self._remember("approval", token_reference(token), "denied" if denied else "refused",
                       detail=str(reason or ""))
        return denied

    def _remember(self, kind: str, subject: str, status: str, *,
                  detail: str = "", workflow_id: str = "") -> None:
        """Write one run line, and never let the writing fail the run.

        A memory that is missing, full or corrupt is a gap in the record; it is
        not a reason for a workflow that already happened to report failure.
        """
        writer = getattr(self.memory, "record_run", None)
        if not callable(writer):
            return
        try:
            writer(kind, subject, status, detail=detail, workflow_id=workflow_id)
        except Exception:  # noqa: BLE001 - the run already happened
            pass

    # ------------------------------------------------------------------ read
    def status(self, workflow_id: str) -> Dict[str, Any]:
        snapshot = self.orchestrator.snapshot(workflow_id)
        view = self._public(snapshot)
        view["approval"] = self._live_approval(workflow_id)
        # Redact the whole view again, now that the approval is in it: its
        # binding and any reason string come from a step's own code and must not
        # be the one corner of the document the redactor never saw.
        return self.runtime.redactor.redact_obj(view)

    def _live_approval(self, workflow_id: str) -> Dict[str, Any]:
        row = self.runtime.store.get(workflow_id)
        if row is None:
            return {"state": "missing"}
        spec = self.registry.get(row.name)
        if row.current_step_index >= len(spec.steps):
            return {"state": "not_applicable"}
        step = spec.steps[row.current_step_index]
        if not step.requires_approval or step.binding_for is None:
            return {"state": "not_applicable"}
        try:
            binding = step.binding_for(row.context())
        except Exception as exc:  # noqa: BLE001 - a binding that cannot be built is a state
            return {"state": "unavailable", "reason": str(exc)}
        step_row = row.step(row.current_step_index)
        token_ref = step_row.approval_token_ref if step_row is not None else None
        return {"state": self.runtime.gate.describe(binding, token_ref=token_ref),
                "token_ref": token_ref, "operation": binding.operation,
                "target": binding.target}

    # -------------------------------------------------------------- internal
    def _spec_for(self, workflow_id: str) -> SagaSpec:
        row = self.runtime.store.get(workflow_id)
        if row is None:
            raise SagaError(f"no saga {workflow_id!r}")
        return self.registry.get(row.name)

    def _public(self, snapshot: Dict[str, Any]) -> Dict[str, Any]:
        view = dict(snapshot)
        view.pop("approval_token", None)
        return self.runtime.redactor.redact_obj(view)

    def _deliver(self, snapshot: Dict[str, Any], spec: SagaSpec, *, include_token: bool) -> Dict[str, Any]:
        """Hand a freshly issued token to the channel, then strip it.

        The orchestrator issues a token once per pause, so a resume that finds
        nothing new has nothing to deliver. There is deliberately no "already
        delivered" set here: a workflow can pause twice (two approval steps, or
        one after a retry) and the second token is as real as the first.
        """
        raw_token = snapshot.get("approval_token")
        step_index = int(snapshot.get("current_step_index", 0))
        step = spec.steps[step_index] if step_index < len(spec.steps) else None
        # The binding is built from the context the orchestrator itself uses - the
        # stored one, before redaction - so the digest a person is asked about is
        # the digest the saga will compare against.
        context = dict(snapshot.get("context") or {})
        view = self._public(snapshot)
        if raw_token is not None and self.approval_channel is not None:
            approval = self.runtime.gate.get(raw_token)
            if approval is None:
                raise SagaError(
                    "the orchestrator handed out an approval token the gate does not hold")
            row = self.runtime.store.get(view["workflow_id"])
            step_row = row.step(step_index) if row is not None else None
            token_ref = self._checked_token_ref(step_row, raw_token)
            self.approval_channel.deliver_request(
                workflow_id=view["workflow_id"],
                step_name=step.name if step is not None else "",
                binding=self._binding_for(step, context, step_index),
                expires_at=approval.expires_at,
                token_ref=token_ref,
                raw_token=raw_token)
        if include_token and raw_token is not None:
            view["approval_token"] = raw_token
        return view

    @staticmethod
    def _checked_token_ref(step_row: Any, raw_token: str) -> str:
        """The reference the gate issued, and a refusal if the row disagrees.

        The row's reference is what ``status()`` and the saga's own spend use, so
        it is the one to deliver. It is also checked against the token itself: a
        row that names one approval while the token is another would send a person
        to approve an action nobody is waiting on, and that is worth a failure.
        """
        issued = token_reference(raw_token)
        stored = getattr(step_row, "approval_token_ref", None) if step_row is not None else None
        if stored and str(stored) != issued:
            raise SagaError(
                f"the step row references approval {stored} and the issued token is {issued}:"
                " refusing to deliver a request that does not match the stored one")
        return str(stored) if stored else issued

    @staticmethod
    def _binding_for(step: Any, context: Dict[str, Any], index: int) -> ActionBinding:
        """The action a step's approval is for, or a refusal.

        There used to be a fallback here: an anonymous ``operation="unknown"``
        binding when a step had no ``binding_for``. A channel that shows a person
        "unknown" and then spends an approval for something else is worse than a
        failure, so a step that needs an approval and cannot name its action now
        refuses to be delivered at all.
        """
        if step is None:
            raise SagaError(f"step {index} is not in the spec, so its approval cannot be named")
        if step.binding_for is None:
            raise SagaError(
                f"step {step.name!r} requires an approval and has no binding_for:"
                " refusing to deliver a request for an action that cannot be named")
        binding = step.binding_for(context)
        if not isinstance(binding, ActionBinding):
            raise SagaError(
                f"step {step.name!r} built {type(binding).__name__}, not an ActionBinding")
        return binding


def _credential_keys(value: Any, path: str = "", found: Optional[List[str]] = None) -> List[str]:
    """Every credential-shaped key anywhere in a context, with where it sits.

    Recursive, because a token nested in a list of tool arguments is the same
    mistake as one at the top level - and the first version of this check only
    looked at the top level, which is the shape of every allowlist that gets
    walked around. Hyphens are normalised to underscores, so ``api-key`` and
    ``api_key`` are one name rather than two.
    """
    found = [] if found is None else found
    if isinstance(value, Mapping):
        for key, item in value.items():
            name = str(key).strip().lower().replace("-", "_")
            here = f"{path}.{key}" if path else str(key)
            for forbidden in FORBIDDEN_CONTEXT_KEYS:
                if name == forbidden or name.endswith("_" + forbidden):
                    found.append(here)
                    break
            _credential_keys(item, here, found)
    elif isinstance(value, (list, tuple, set, frozenset)):
        for position, item in enumerate(value):
            _credential_keys(item, f"{path}[{position}]", found)
    return found


def _refuse_credentials(context: Any) -> None:
    """Refuse a context whose keys ask for a raw credential, at any depth."""
    if context is None:
        return
    if not isinstance(context, Mapping):
        raise CredentialInContext("the initial context must be a mapping")
    offending = _credential_keys(context)
    if offending:
        raise CredentialInContext(
            "the initial context carries credential-shaped keys"
            f" {sorted(set(offending))}: load secrets from the vault and register them"
            " with the redactor instead of putting them in the saga")


def _register_vault_secrets(vault: Any, redactor: SecretRedactor) -> None:
    """Load the vault so every stored value reaches this runtime's redactor.

    ``EncryptedCredentialVault`` (``core/vault.py:196``) registers each decrypted
    value with the redactor it was built with, on the only path that holds the
    plaintext: ``load()`` -> ``_register_with_redactor()`` (``core/vault.py:243``),
    reached through ``ensure_loaded()`` (``core/vault.py:340``). It never returns a
    value here, and ``get()`` is not used: that one requires an approval gate.

    This is a contract, not a guess. A vault with no ``ensure_loaded()``, or one
    built with a different redactor, is refused rather than accepted as a hook
    that registers nothing - which is what the previous duck-typed version did.
    """
    ensure = getattr(vault, "ensure_loaded", None)
    if not callable(ensure):
        raise SagaValidationError(
            "the injected vault has no ensure_loaded(): pass the repo's"
            " EncryptedCredentialVault (core/vault.py) or no vault at all")
    if getattr(vault, "redactor", None) is not redactor:
        raise SagaValidationError(
            "the vault was built with another redactor, so its values would never be"
            " scrubbed: build it with this runtime's redactor")
    ensure()
