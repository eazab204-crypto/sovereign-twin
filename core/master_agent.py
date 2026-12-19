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
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Protocol, Tuple

from core.approval import ActionBinding, AuditLog, DurableApprovalGate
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
        try:
            seq = int(payload["seq"])
        except (TypeError, ValueError) as exc:
            raise RuntimeIntegrityError(
                f"the audit anchor at {self.path} has a non-numeric sequence") from exc
        return AuditAnchor(seq=seq, entry_hash=str(payload["entry_hash"]))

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
        with self._lock:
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

    def close(self) -> None:
        self.store.close()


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
                 recovery_after_s: float = 30.0) -> None:
        self.runtime = runtime
        self.registry = registry
        self.approval_channel = approval_channel
        self.orchestrator = orchestrator if orchestrator is not None else SagaOrchestrator(
            runtime.store, clock=runtime.clock, recovery_after_s=recovery_after_s)

    # ------------------------------------------------------------------ open
    @classmethod
    def open(cls, state_dir: Any, *, specs: Mapping[str, SagaSpec],
             clock: Callable[[], float] = time.time,
             redactor: Optional[SecretRedactor] = None,
             vault: Any = None,
             approval_channel: Optional[ApprovalChannel] = None,
             anchor_path: Any = None,
             recovery_after_s: float = 30.0) -> "MasterAgent":
        clean = redactor if redactor is not None else SecretRedactor({})
        if vault is not None:
            _register_vault_secrets(vault, clean)
        runtime = build_runtime(state_dir, clock=clock, redactor=clean,
                                anchor_path=anchor_path)
        agent = cls(runtime, registry=SpecRegistry(specs),
                    approval_channel=approval_channel,
                    recovery_after_s=recovery_after_s)
        agent.verify_integrity()
        return agent

    def close(self) -> None:
        self.runtime.close()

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
        }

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
        return self._public(snapshot)

    def run_or_resume(self, workflow_id: str, *, include_token: bool = False) -> Dict[str, Any]:
        spec = self._spec_for(workflow_id)
        self._before()
        snapshot = self.orchestrator.resume(workflow_id, spec)
        self._after()
        return self._deliver(snapshot, spec, include_token=include_token)

    def resolve_manual(self, workflow_id: str, step_index: int, outcome: str, note: str = "") -> Dict[str, Any]:
        spec = self._spec_for(workflow_id)
        self._before()
        snapshot = self.orchestrator.resolve_manual(workflow_id, step_index, outcome, note, spec)
        self._after()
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
        return granted

    def deny_by_token(self, token: str, reason: str = "") -> bool:
        self._before()
        denied = self.runtime.gate.deny(token, reason)
        self._after()
        return denied

    # ------------------------------------------------------------------ read
    def status(self, workflow_id: str) -> Dict[str, Any]:
        snapshot = self.orchestrator.snapshot(workflow_id)
        view = self._public(snapshot)
        view["approval"] = self._live_approval(workflow_id)
        return view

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
        view = self._public(snapshot)
        if raw_token is not None and self.approval_channel is not None:
            binding = None
            if step is not None and step.binding_for is not None:
                binding = step.binding_for(view.get("context", {}))
            self.approval_channel.deliver_request(
                workflow_id=view["workflow_id"],
                step_name=step.name if step is not None else "",
                binding=binding if binding is not None else ActionBinding(operation="unknown"),
                expires_at=None,
                token_ref=str(getattr(step, "name", "")),
                raw_token=raw_token)
        if include_token and raw_token is not None:
            view["approval_token"] = raw_token
        return view


def _refuse_credentials(context: Any) -> None:
    """Refuse a context whose keys ask for a raw credential."""
    if context is None:
        return
    if not isinstance(context, Mapping):
        raise CredentialInContext("the initial context must be a mapping")
    offending: List[str] = []
    for key in context:
        lowered = str(key).strip().lower()
        for forbidden in FORBIDDEN_CONTEXT_KEYS:
            if lowered == forbidden or lowered.endswith("_" + forbidden):
                offending.append(str(key))
                break
    if offending:
        raise CredentialInContext(
            "the initial context carries credential-shaped keys"
            f" {sorted(set(offending))}: load secrets from the vault and register them"
            " with the redactor instead of putting them in the saga")


def _register_vault_secrets(vault: Any, redactor: SecretRedactor) -> int:
    """Load the vault and register every stored value with the redactor.

    The vault registers what it loads when it was built with this redactor; this
    also covers a vault built without one, and it never prints a value.
    """
    if hasattr(vault, "ensure_loaded"):
        vault.ensure_loaded()
    elif hasattr(vault, "load"):
        vault.load()
    registered = 0
    for entry in vault.list_entries() if hasattr(vault, "list_entries") else []:
        name = entry.get("name") if isinstance(entry, Mapping) else getattr(entry, "name", None)
        if not name:
            continue
        item = vault.get(name) if hasattr(vault, "get") else None
        value = item.get("value") if isinstance(item, Mapping) else item
        if isinstance(value, str) and redactor.add(value, str(name)):
            registered += 1
    return registered
