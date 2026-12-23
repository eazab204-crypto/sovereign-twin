"""A durable saga orchestrator: multi-step work that can be resumed and undone.

The gate in :mod:`core.approval` answers one question - may this one action
happen - and remembers the answer across a restart. A saga is the layer above
it: several steps that have to happen in order, where a step that fails after
another has already succeeded means the earlier work has to be undone, and where
the process can die between any two lines.

Four rules shape everything here:

* **Write-ahead intent.** A step is persisted as ``RUNNING`` before its
  ``execute()`` is called, so a crash leaves evidence that the side effect may
  have happened. Recovery never guesses: a non-idempotent step that was left
  running halts for a person rather than being run again or skipped.
* **Fail closed.** The default for ``idempotent`` is ``False``, the default for
  ``retryable`` is "never", the default for ``max_retries`` is ``0``, and an
  unknown state is refused rather than treated as one of the known ones.
* **One runner.** Every claim is ``UPDATE ... WHERE workflow_id = ? AND status =
  ? AND version = ?`` with a ``rowcount == 1`` check, so two threads or two
  processes racing ``resume()`` cannot both execute a step.
* **The state is the record.** Context, results and errors are redacted before
  they are written and before they are hashed, an approval is stored only as the
  digest of its token, and the audit entry for a transition commits in the same
  transaction as the transition when the two tables share a file.

What this deliberately does not do, stated rather than left to be found: it is
one SQLite file, so it is not a distributed lock and two hosts are not
coordinated; when the saga store, the approval gate and the audit log are on
different files, their writes are separate transactions and a crash between them
can leave one without the other; and it does not decide who may say yes - that
is ``DurableApprovalGate.grant()``, exactly as before.

The four gaps the 4C-3 report documented are still open and are not touched
here: ``no_next`` counted as a settled success, a close-delimited body counted
rather than chunk framing decoded, the DNS rebinding window between the hop
check and the connection, and the temporary-file race in ``download.cancel()``.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.approval import (
    ActionBinding,
    AuditLog,
    DurableApprovalGate,
    token_reference,
    validate_ttl,
)

#: Every state a saga can be in. Nothing else is written to ``sagas.status``.
SAGA_PENDING = "PENDING"
SAGA_RUNNING = "RUNNING"
SAGA_AWAITING_APPROVAL = "AWAITING_APPROVAL"
SAGA_COMPENSATING = "COMPENSATING"
SAGA_COMPLETED = "COMPLETED"
SAGA_COMPENSATED = "COMPENSATED"
SAGA_COMPENSATION_FAILED = "COMPENSATION_FAILED"
SAGA_FAILED_AFTER_PIVOT = "FAILED_AFTER_PIVOT"
SAGA_NEEDS_MANUAL_REVIEW = "NEEDS_MANUAL_REVIEW"
#: Stopped by a person, before it finished. Not a failure and not a completion: the
#: steps that ran ran, the ones after them never did, and the receipt has to say both.
SAGA_CANCELLED = "CANCELLED"

SAGA_STATES = frozenset({
    SAGA_PENDING, SAGA_RUNNING, SAGA_AWAITING_APPROVAL, SAGA_COMPENSATING,
    SAGA_COMPLETED, SAGA_COMPENSATED, SAGA_COMPENSATION_FAILED,
    SAGA_FAILED_AFTER_PIVOT, SAGA_NEEDS_MANUAL_REVIEW, SAGA_CANCELLED,
})

#: A saga in one of these is finished: ``resume()`` returns it unchanged.
TERMINAL_SAGA_STATES = frozenset({
    SAGA_COMPLETED, SAGA_COMPENSATED, SAGA_COMPENSATION_FAILED,
    SAGA_FAILED_AFTER_PIVOT, SAGA_NEEDS_MANUAL_REVIEW, SAGA_CANCELLED,
})

STEP_PENDING = "PENDING"
STEP_AWAITING_APPROVAL = "AWAITING_APPROVAL"
STEP_RUNNING = "RUNNING"
STEP_SUCCEEDED = "SUCCEEDED"
STEP_FAILED = "FAILED"
STEP_SKIPPED = "SKIPPED"
STEP_COMPENSATING = "COMPENSATING"
STEP_COMPENSATED = "COMPENSATED"
STEP_COMPENSATION_FAILED = "COMPENSATION_FAILED"
STEP_NEEDS_MANUAL_REVIEW = "NEEDS_MANUAL_REVIEW"

STEP_STATES = frozenset({
    STEP_PENDING, STEP_AWAITING_APPROVAL, STEP_RUNNING, STEP_SUCCEEDED,
    STEP_FAILED, STEP_SKIPPED, STEP_COMPENSATING, STEP_COMPENSATED,
    STEP_COMPENSATION_FAILED, STEP_NEEDS_MANUAL_REVIEW,
})

#: The most a context, a result or an error may occupy once encoded.
MAX_JSON_BYTES = 64 * 1024


#: Step states that mean the step's work happened, as far as the store knows.
RAN_STEP_STATES = frozenset({STEP_SUCCEEDED, STEP_COMPENSATED, STEP_COMPENSATION_FAILED})
#: Step states that mean it never ran and never will.
NOT_RUN_STEP_STATES = frozenset({STEP_PENDING, STEP_AWAITING_APPROVAL})


def _partial(row: "SagaRow") -> Dict[str, Any]:
    """What this saga did, what it did not, and what cannot be told.

    A receipt that only carries a status word cannot answer the question a person
    actually asks after a stop: did the send happen, and did the one after it? So every
    snapshot carries this, and it separates the three answers that look alike from
    outside - ran, did not run, and may have run - instead of collapsing them into
    "failed".
    """
    ran = [step.step_index for step in row.steps if step.status in RAN_STEP_STATES]
    not_run = [step.step_index for step in row.steps if step.status in NOT_RUN_STEP_STATES]
    unknown = [step.step_index for step in row.steps if step.status == STEP_RUNNING]
    failed = [step.step_index for step in row.steps if step.status == STEP_FAILED]
    if row.status == SAGA_COMPLETED:
        stopped = "completed"
    elif row.status == SAGA_CANCELLED:
        stopped = "cancelled"
    elif unknown:
        stopped = "uncertain"
    elif row.status in (SAGA_FAILED_AFTER_PIVOT, SAGA_COMPENSATION_FAILED,
                        SAGA_NEEDS_MANUAL_REVIEW):
        stopped = "failed"
    elif row.status in (SAGA_COMPENSATED, SAGA_COMPENSATING):
        stopped = "undone"
    else:
        stopped = "not_finished"
    return {"stopped": stopped, "reason": row.error_text or "",
            "ran": ran, "not_run": not_run, "failed": failed, "unknown": unknown,
            "execution_uncertain": bool(unknown)}


class SagaError(RuntimeError):
    """Base class for a saga that will not do what it was asked."""


class SagaValidationError(SagaError, ValueError):
    """A spec, a context or an argument is refused before anything is written."""


class SagaConflict(SagaError):
    """Another runner claimed this transition first, or the state moved on."""


def never_retry(exc: BaseException) -> bool:
    """The default: a failure is not transient unless the caller says so."""
    return False


def _redact_tree(value: Any, clean: Callable[[Any], str]) -> Any:
    """Redact every string in a payload before it is encoded.

    Redacting the encoded text instead would leave a secret that contains a quote
    or a backslash able to break the JSON it sits in, and the row would then hold
    something that is not JSON at all.
    """
    if isinstance(value, str):
        return clean(value)
    if isinstance(value, dict):
        return {clean(key): _redact_tree(item, clean) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact_tree(item, clean) for item in value]
    return value


def _json_bytes(payload: Any, *, name: str,
                clean: Optional[Callable[[Any], str]] = None) -> str:
    """One encoding for everything written: no NaN, no infinity, size-capped."""
    if clean is not None:
        payload = _redact_tree(payload, clean)
    try:
        text = json.dumps(payload, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise SagaValidationError(f"{name} is not JSON-serialisable: {exc}") from None
    size = len(text.encode("utf-8"))
    if size > MAX_JSON_BYTES:
        raise SagaValidationError(
            f"{name} is {size} UTF-8 bytes, over the {MAX_JSON_BYTES} byte cap")
    return text


class _StepHeartbeat:
    """Keeps a running step's liveness stamp fresh while its work runs.

    Abandonment is a decision about a process nobody can see, so it is made on
    evidence: a step is only treated as abandoned when the stamp its own runner
    keeps writing has gone quiet for longer than the lease. The stamp is written
    on a connection of its own, because the runner that owns the step holds the
    store's lock across ``execute`` and a thread that waited for that lock would
    write nothing until the work it is meant to cover had already finished.

    A heartbeat that cannot be written is dropped and tried again on the next
    tick. If every write fails, the stamp goes stale and a second runner halts the
    step for a person, which is the fail-safe direction: the cost is a pause, and
    the alternative is a double effect.
    """

    def __init__(self, path: Any, workflow_id: str, step_index: int, *,
                 interval_s: float, clock: Callable[[], float]) -> None:
        self.path = Path(path)
        self.workflow_id = workflow_id
        self.step_index = int(step_index)
        self.interval_s = max(0.2, float(interval_s))
        self.clock = clock
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.written = 0
        self.failed = 0

    def _tick(self) -> None:
        try:
            connection = sqlite3.connect(str(self.path), timeout=5.0)
        except sqlite3.Error:
            self.failed += 1
            return
        try:
            connection.execute("PRAGMA busy_timeout=5000")
            connection.execute(
                "UPDATE saga_steps SET updated_at = ? WHERE workflow_id = ?"
                " AND step_index = ? AND status = ?",
                (float(self.clock()), self.workflow_id, self.step_index, STEP_RUNNING))
            connection.commit()
            self.written += 1
        except sqlite3.Error:
            self.failed += 1
        finally:
            try:
                connection.close()
            except sqlite3.Error:
                pass

    def _run(self) -> None:
        while not self._stop.wait(self.interval_s):
            self._tick()

    def __enter__(self) -> "_StepHeartbeat":
        self._thread = threading.Thread(target=self._run, name="saga-heartbeat", daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc: Any) -> bool:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=max(1.0, self.interval_s * 2))
        return False


@dataclass(frozen=True)
class SagaStep:
    """One step of a saga, and everything that decides how it may be run.

    ``compensate`` is what makes a step reversible. A step without one is a
    *pivot*: once it has succeeded, the saga can never honestly report that it
    was undone, which is why the state machine has ``FAILED_AFTER_PIVOT``.
    """

    name: str
    execute: Callable[[Dict[str, Any]], Dict[str, Any]]
    compensate: Optional[Callable[[Dict[str, Any], Dict[str, Any]], Optional[Dict[str, Any]]]] = None
    idempotent: bool = False
    requires_approval: bool = False
    binding_for: Optional[Callable[[Dict[str, Any]], ActionBinding]] = None
    approval_ttl_s: Optional[float] = None
    retryable: Callable[[BaseException], bool] = never_retry
    max_retries: int = 0
    #: A raise from this step is treated the way a crash is: the saga stops for a
    #: person rather than deciding the step did nothing. For a step that writes
    #: something which cannot be repeated, "it raised" and "it may have written"
    #: are the same fact, and only a person can say which happened.
    halts_on_raise: bool = False
    #: The step only reads. A read can be repeated and can never leave a partial
    #: effect behind, so it is allowed to fail cleanly without either of the two
    #: flags above. Declared rather than assumed: ``validate`` refuses a step that
    #: is neither reversible, nor repeatable, nor a declared read.
    reads_only: bool = False

    @property
    def is_pivot(self) -> bool:
        return self.compensate is None

    def __post_init__(self) -> None:
        self.validate()

    def validate(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise SagaValidationError("a step needs a name")
        if not callable(self.execute):
            raise SagaValidationError(f"step {self.name!r}: execute has to be callable")
        if self.compensate is not None and not callable(self.compensate):
            raise SagaValidationError(f"step {self.name!r}: compensate has to be callable or None")
        for flag in ("idempotent", "requires_approval", "halts_on_raise", "reads_only"):
            value = getattr(self, flag)
            if not isinstance(value, bool):
                raise SagaValidationError(f"step {self.name!r}: {flag} has to be a bool")
        if self.requires_approval and self.binding_for is None:
            raise SagaValidationError(
                f"step {self.name!r}: a step that needs approval needs binding_for")
        if self.binding_for is not None and not callable(self.binding_for):
            raise SagaValidationError(f"step {self.name!r}: binding_for has to be callable")
        if self.approval_ttl_s is not None:
            try:
                validate_ttl(self.approval_ttl_s, name=f"step {self.name!r} approval_ttl_s")
            except ValueError as exc:
                raise SagaValidationError(str(exc)) from None
        if not callable(self.retryable):
            raise SagaValidationError(f"step {self.name!r}: retryable has to be callable")
        if isinstance(self.max_retries, bool) or not isinstance(self.max_retries, int):
            raise SagaValidationError(f"step {self.name!r}: max_retries has to be an int")
        if self.max_retries < 0:
            raise SagaValidationError(f"step {self.name!r}: max_retries cannot be negative")
        if self.max_retries > 0 and not self.idempotent:
            # It could never be used: a non-idempotent step is never retried, and
            # accepting the number would be a promise the engine does not keep.
            raise SagaValidationError(
                f"step {self.name!r}: a step that is not idempotent cannot retry")
        if (self.compensate is None and not self.idempotent and not self.halts_on_raise
                and not self.reads_only):
            # The next workflow will be written by somebody who is not thinking
            # about this, so the rule lives in the engine rather than in the three
            # steps somebody happened to think about.
            raise SagaValidationError(
                f"step {self.name!r} can neither be undone nor repeated: it has no "
                "compensate, is not idempotent and does not halt on a raise, so a "
                "raise from it would be recorded as a clean failure over a write that "
                "may have landed. Declare one of them - compensate=<callable> if the "
                "work can be undone, idempotent=True if running it twice is safe, "
                "halts_on_raise=True if a raise must go to a person, or "
                "reads_only=True if the step only reads and has no effect to lose.")

@dataclass(frozen=True)
class SagaSpec:
    """A named, ordered list of steps. Validated once, at construction."""

    name: str
    steps: Tuple[SagaStep, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            raise SagaValidationError("a saga needs a name")
        if not isinstance(self.steps, tuple):
            object.__setattr__(self, "steps", tuple(self.steps))
        if not self.steps:
            raise SagaValidationError("a saga needs at least one step")
        seen: Dict[str, int] = {}
        for position, step in enumerate(self.steps):
            if not isinstance(step, SagaStep):
                raise SagaValidationError(f"step {position} is not a SagaStep")
            step.validate()
            if step.name in seen:
                raise SagaValidationError(
                    f"step name {step.name!r} is used twice (positions "
                    f"{seen[step.name]} and {position})")
            seen[step.name] = position

    @property
    def names(self) -> Tuple[str, ...]:
        return tuple(step.name for step in self.steps)

    def step_at(self, index: int) -> SagaStep:
        try:
            return self.steps[index]
        except IndexError:
            raise SagaValidationError(f"the saga has no step {index}") from None


@dataclass
class StepRow:
    """One ``saga_steps`` row, as the store holds it."""

    workflow_id: str
    step_index: int
    step_name: str
    status: str
    attempt_count: int = 0
    idempotency_key: Optional[str] = None
    approval_token_ref: Optional[str] = None
    input_digest: str = ""
    result_json: str = ""
    comp_result_json: str = ""
    error_text: str = ""
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    updated_at: float = 0.0

    def result(self) -> Dict[str, Any]:
        return json.loads(self.result_json) if self.result_json else {}

    def comp_result(self) -> Dict[str, Any]:
        return json.loads(self.comp_result_json) if self.comp_result_json else {}


@dataclass
class SagaRow:
    """One ``sagas`` row plus its steps, as the store holds them."""

    workflow_id: str
    name: str
    status: str
    current_step_index: int
    pivot_passed: int
    context_json: str
    error_text: str
    version: int
    created_at: float
    updated_at: float
    steps: List[StepRow]

    def context(self) -> Dict[str, Any]:
        return json.loads(self.context_json) if self.context_json else {}

    def step(self, index: int) -> Optional[StepRow]:
        for row in self.steps:
            if row.step_index == index:
                return row
        return None


SAGA_COLUMNS = ("workflow_id", "name", "status", "current_step_index", "pivot_passed",
                "context_json", "error_text", "version", "created_at", "updated_at")
STEP_COLUMNS = ("workflow_id", "step_index", "step_name", "status", "attempt_count",
                "idempotency_key", "approval_token_ref", "input_digest", "result_json",
                "comp_result_json", "error_text", "started_at", "finished_at", "updated_at")


class SagaStore:
    """The two tables, one connection, and every transition as one transaction.

    Every public method takes ``self.lock``; the ``_locked`` helpers assume the
    caller holds it. The connection is shared between threads
    (``check_same_thread=False``), which is exactly why the lock covers reads as
    well as writes.
    """

    def __init__(self, path: Any, *, redactor: Any = None, audit: Optional[AuditLog] = None,
                 gate: Optional[DurableApprovalGate] = None, clock: Callable[[], float] = time.time) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.redactor = redactor
        # The gate is checked before anything is opened: a store that is refused
        # must not leave a connection behind on the file it refused. The check
        # reads the gate's path and clock, so it needs nothing from the audit.
        if gate is not None and Path(gate.path).resolve() != self.path.resolve():
            raise SagaValidationError(
                "the approval gate is on another file, so its spend could not join this "
                "transaction: pass a gate on the saga's own file")
        if gate is not None and gate.clock != clock:
            raise SagaValidationError(
                "the gate and the store must read one clock, or an approval can expire "
                "between the two reads")
        self.audit = audit if audit is not None else AuditLog(self.path, redactor=redactor, clock=clock)
        self._owns_audit = audit is None
        self._owns_gate = gate is None
        self.gate = gate if gate is not None else DurableApprovalGate(
            self.path, redactor=redactor, clock=clock, audit=self.audit)
        self.clock = clock
        self.lock = threading.RLock()
        self._db = sqlite3.connect(str(self.path), timeout=5.0, check_same_thread=False,
                                   isolation_level=None)
        self._db.execute("PRAGMA busy_timeout=5000")
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS sagas ("
            " workflow_id TEXT PRIMARY KEY, name TEXT NOT NULL, status TEXT NOT NULL,"
            " current_step_index INTEGER NOT NULL, pivot_passed INTEGER NOT NULL DEFAULT 0,"
            " context_json TEXT NOT NULL, error_text TEXT NOT NULL DEFAULT '',"
            " version INTEGER NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL)")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS saga_steps ("
            " workflow_id TEXT NOT NULL, step_index INTEGER NOT NULL, step_name TEXT NOT NULL,"
            " status TEXT NOT NULL, attempt_count INTEGER NOT NULL DEFAULT 0,"
            " idempotency_key TEXT, approval_token_ref TEXT,"
            " input_digest TEXT NOT NULL DEFAULT '', result_json TEXT NOT NULL DEFAULT '',"
            " comp_result_json TEXT NOT NULL DEFAULT '', error_text TEXT NOT NULL DEFAULT '',"
            " started_at REAL, finished_at REAL, updated_at REAL NOT NULL,"
            " PRIMARY KEY (workflow_id, step_index), UNIQUE (workflow_id, step_name))")
        self._db.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS saga_steps_idempotency"
            " ON saga_steps (workflow_id, idempotency_key) WHERE idempotency_key IS NOT NULL")
        self._same_file = (Path(self.audit.path).resolve() == self.path.resolve())

    # ---------------------------------------------------------------- helpers
    def _clean(self, value: Any) -> str:
        text = "" if value is None else str(value)
        redactor = self.redactor if self.redactor is not None else self.audit.redactor
        return redactor.redact(text) if redactor is not None else text

    def _rollback(self) -> None:
        if self._db.in_transaction:
            self._db.execute("ROLLBACK")

    def _record_locked(self, event: str, *, decision: str, subject: str = "", detail: str = "",
                       workflow_id: str, step_index: Optional[int]) -> None:
        """The audit entry for a transition, in the transition's own transaction."""
        if self._same_file:
            self.audit._append_locked(self._db, event, decision=decision, subject=subject,
                                      detail=detail, workflow_id=workflow_id,
                                      step_index=step_index)
        else:
            self.audit.append(event, decision=decision, subject=subject, detail=detail,
                              workflow_id=workflow_id, step_index=step_index)

    # ------------------------------------------------------------------ write
    def create(self, workflow_id: str, spec: "SagaSpec", context: Dict[str, Any]) -> SagaRow:
        """Write the saga and one row per step, atomically, and audit it."""
        if not isinstance(spec, SagaSpec):
            raise SagaValidationError("create() takes a SagaSpec")
        if not isinstance(workflow_id, str) or not workflow_id.strip():
            raise SagaValidationError("a workflow_id is required")
        if not isinstance(context, dict):
            raise SagaValidationError("initial_context has to be a dict")
        context_json = _json_bytes(context, name="initial_context", clean=self._clean)
        now = float(self.clock())
        with self.lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                exists = self._db.execute("SELECT 1 FROM sagas WHERE workflow_id = ?",
                                          (workflow_id,)).fetchone()
                if exists is not None:
                    raise SagaConflict(f"workflow {workflow_id!r} already exists")
                self._db.execute(
                    "INSERT INTO sagas (workflow_id, name, status, current_step_index,"
                    " pivot_passed, context_json, error_text, version, created_at, updated_at)"
                    " VALUES (?, ?, ?, 0, 0, ?, '', 1, ?, ?)",
                    (workflow_id, self._clean(spec.name), SAGA_PENDING, context_json,
                     now, now))
                for index, step in enumerate(spec.steps):
                    self._db.execute(
                        "INSERT INTO saga_steps (workflow_id, step_index, step_name, status,"
                        " attempt_count, updated_at) VALUES (?, ?, ?, ?, 0, ?)",
                        (workflow_id, index, step.name, STEP_PENDING, now))
                self._record_locked("saga_created", decision="pending", subject=spec.name,
                                    detail=f"{len(spec.steps)} steps", workflow_id=workflow_id,
                                    step_index=None)
                self._db.execute("COMMIT")
                created = self._get_locked(workflow_id)
            except BaseException:
                self._rollback()
                raise
        return created  # type: ignore[return-value]

    def transition(self, workflow_id: str, *, expect_status: str, expect_version: int,
                   new_status: str, event: str, decision: str, detail: str = "",
                   step_index: Optional[int] = None,
                   saga_fields: Optional[Dict[str, Any]] = None,
                   step_fields: Optional[Dict[str, Any]] = None,
                   consume: Optional[Tuple[DurableApprovalGate, ActionBinding, Optional[str]]] = None) -> None:
        """One claim: the saga CAS, its step row, the approval and the audit entry.

        Everything happens inside one ``BEGIN IMMEDIATE``. When ``consume`` is
        given, the approval is spent on this same connection with the gate's own
        conditions repeated, so a failure later in the transaction leaves the
        approval unspent as well.
        """
        if new_status not in SAGA_STATES:
            raise SagaValidationError(f"{new_status!r} is not a saga state")
        saga_fields = dict(saga_fields or {})
        step_fields = dict(step_fields or {})
        allowed_saga = {"current_step_index", "pivot_passed", "context_json", "error_text"}
        allowed_step = {"status", "attempt_count", "approval_token_ref", "input_digest",
                        "result_json", "comp_result_json", "error_text", "started_at",
                        "finished_at", "idempotency_key"}
        unknown = set(saga_fields) - allowed_saga
        if unknown:
            raise SagaValidationError(f"unknown saga fields: {sorted(unknown)}")
        unknown = set(step_fields) - allowed_step
        if unknown:
            raise SagaValidationError(f"unknown step fields: {sorted(unknown)}")
        if step_fields and step_index is None:
            raise SagaValidationError("step fields need a step_index")
        now = float(self.clock())
        with self.lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                columns = ", ".join(f"{name} = ?" for name in saga_fields)
                values = [saga_fields[name] for name in saga_fields]
                sql = ("UPDATE sagas SET status = ?, version = version + 1, updated_at = ?"
                       + (", " + columns if columns else "")
                       + " WHERE workflow_id = ? AND status = ? AND version = ?")
                updated = self._db.execute(
                    sql, (new_status, now, *values, workflow_id, expect_status,
                          int(expect_version))).rowcount
                if updated != 1:
                    raise SagaConflict(
                        f"workflow {workflow_id!r} moved on: it is no longer "
                        f"{expect_status} at version {expect_version}")
                if step_fields:
                    assignments = ", ".join(f"{name} = ?" for name in step_fields)
                    self._db.execute(
                        f"UPDATE saga_steps SET {assignments}, updated_at = ?"
                        " WHERE workflow_id = ? AND step_index = ?",
                        (*[step_fields[name] for name in step_fields], now, workflow_id,
                         int(step_index)))  # type: ignore[arg-type]
                reference = None
                if consume is not None:
                    reference = self._consume_locked(consume[0], consume[1], now, consume[2])
                self._record_locked(event, decision=decision,
                                    subject=self._clean(reference or workflow_id),
                                    detail=self._clean(detail), workflow_id=workflow_id,
                                    step_index=step_index)
                self._db.execute("COMMIT")
            except BaseException:
                self._rollback()
                raise

    def _consume_locked(self, gate: DurableApprovalGate, binding: ActionBinding,
                        now: float, token_ref: Optional[str]) -> str:
        """Spend the approval on this transaction's connection, or refuse.

        The conditions are the gate's own, repeated here because the spend has to
        be part of this transaction: if the audit write fails afterwards, the
        rollback takes the spend with it and the approval stays live.
        """
        digest = binding.digest()
        # The same question describe() asks, through the same method, so the two
        # cannot disagree about which approval is live - and the reference means a
        # saga spends only the approval it issued, never one another saga issued
        # for the same action.
        token = gate.live_token(binding, token_ref=token_ref)
        if token is None:
            raise SagaConflict("the approval for this step is not live, so it cannot be spent")
        updated = self._db.execute(
            "UPDATE approvals SET consumed_at = ? WHERE token = ? AND consumed_at IS NULL"
            " AND approved_at IS NOT NULL AND expires_at > ? AND digest = ?",
            (now, token, now, digest)).rowcount
        if updated != 1:
            raise SagaConflict("the approval was spent by another runner")
        return token_reference(token)

    # ------------------------------------------------------------------- read
    def get(self, workflow_id: str) -> Optional[SagaRow]:
        with self.lock:
            return self._get_locked(workflow_id)

    def _get_locked(self, workflow_id: str) -> Optional[SagaRow]:
        row = self._db.execute(
            f"SELECT {', '.join(SAGA_COLUMNS)} FROM sagas WHERE workflow_id = ?",
            (workflow_id,)).fetchone()
        if row is None:
            return None
        values = dict(zip(SAGA_COLUMNS, row))
        steps = [StepRow(**dict(zip(STEP_COLUMNS, step_row)))
                 for step_row in self._db.execute(
                     f"SELECT {', '.join(STEP_COLUMNS)} FROM saga_steps"
                     " WHERE workflow_id = ? ORDER BY step_index", (workflow_id,)).fetchall()]
        return SagaRow(**values, steps=steps)

    def close(self) -> None:
        with self.lock:
            self._db.close()
            if self._owns_gate:
                self.gate.close()
            if self._owns_audit:
                self.audit.close()


class SagaOrchestrator:
    """Runs a saga forward, pauses for approvals, and undoes it in reverse.

    ``execute`` and ``compensate`` are called with the store's lock held, so a
    callable must not call back into this object. That is the price of never
    holding a SQLite transaction across user code: the transaction is committed
    before ``execute`` runs, and the lock is what keeps two runners in one
    process from interleaving.
    """

    def __init__(self, store: SagaStore, *, clock: Callable[[], float] = time.time,
                 sleep: Callable[[float], None] = time.sleep,
                 recovery_after_s: float = 30.0) -> None:
        self.store = store
        self.clock = clock
        self.sleep = sleep
        #: A RUNNING step younger than this is assumed to have a live runner. One
        #: older than it was left behind by a process that died; that is the only
        #: difference the code can see, and it is stated rather than guessed at.
        self.recovery_after_s = validate_ttl(recovery_after_s, name="recovery_after_s")
        self._specs: Dict[str, SagaSpec] = {}
        #: For a workflow whose compensators an operator asked to retry, the step
        #: indices already attempted in this call: each one is tried at most once,
        #: so a compensator that fails again ends the drain instead of looping.
        self._retrying: Dict[str, set] = {}
        #: Tokens issued by the last pause, handed to the caller and never stored.
        self._issued: Dict[str, str] = {}

    # ------------------------------------------------------------------- read
    def get(self, workflow_id: str) -> Optional[SagaRow]:
        return self.store.get(workflow_id)

    def snapshot(self, workflow_id: str) -> Dict[str, Any]:
        """The saga, its steps and the audit head, for a caller to pin."""
        row = self.store.get(workflow_id)
        if row is None:
            raise SagaError(f"no saga {workflow_id!r}")
        return {
            "workflow_id": row.workflow_id,
            "name": row.name,
            "status": row.status,
            "current_step_index": row.current_step_index,
            "pivot_passed": bool(row.pivot_passed),
            "version": row.version,
            "context": row.context(),
            "error": row.error_text,
            "steps": [{"step_index": step.step_index, "name": step.step_name,
                       "status": step.status, "attempt_count": step.attempt_count,
                       "result": step.result(), "comp_result": step.comp_result(),
                       "error": step.error_text} for step in row.steps],
            "audit_head": self.store.audit.head_anchor(),
            "partial": _partial(row),
        }

    # ------------------------------------------------------------------ write
    def create(self, workflow_id: str, spec: SagaSpec, initial_context: Dict[str, Any]) -> Dict[str, Any]:
        row = self.store.create(workflow_id, spec, initial_context)
        self._specs[workflow_id] = spec
        return self.snapshot(workflow_id)

    def resume(self, workflow_id: str, spec: Optional[SagaSpec] = None, *,
               include_token: bool = False) -> Dict[str, Any]:
        """Advance the saga as far as it will go, then return where it stopped.

        ``include_token=False`` leaves the raw token out of the returned snapshot.
        The raw token is a bearer credential, and a snapshot is exactly the kind of
        object that ends up in a log line or in front of a model, so a caller that
        only wants to know where the saga stopped should ask for it to be left out.
        ``MasterAgent.run_or_resume`` passes the flag through: it needs the token to
        hand it to the approval channel, and it strips it from what it returns
        unless its own caller asked.

        The default is False: a bearer token in a snapshot nobody asked for is the
        thing this parameter exists to prevent, and the callers that need it - the
        agent that hands it to the approval channel, and the tests that check what
        an approval is for - say so.
        """
        # The store's lock is held across step.execute() on purpose, and the
        # heartbeat has not changed that yet. The heartbeat removed the reason the
        # lock was originally defended with - a second runner can no longer mistake
        # a slow step for an abandoned one, because the stamp it reads is refreshed
        # by the runner that owns the step - but releasing the lock is still a
        # change to the engine's concurrency contract, and the claim, the execute
        # and the recording are one critical section today. Splitting them into
        # three needs a test with a genuinely separate process on the same file;
        # this suite runs everything in threads that share one connection, so that
        # test does not exist yet and releasing the lock on the strength of the
        # reasoning alone would be the guess this codebase does not accept. What is
        # missing is that test, not the heartbeat.
        with self.store.lock:
            row = self.store._get_locked(workflow_id)
            if row is None:
                raise SagaError(f"no saga {workflow_id!r}")
            active = self._spec_for(workflow_id, row, spec)
            for _ in range(1000):
                row = self.store._get_locked(workflow_id)
                if row is None:
                    raise SagaError(f"no saga {workflow_id!r}")
                if row.status in TERMINAL_SAGA_STATES:
                    break
                try:
                    if row.status in (SAGA_PENDING, SAGA_RUNNING):
                        self._advance_locked(row, active)
                    elif row.status == SAGA_AWAITING_APPROVAL:
                        self._approval_locked(row, active)
                    elif row.status == SAGA_COMPENSATING:
                        self._compensate_locked(row, active)
                    else:
                        raise SagaError(
                            f"the saga is {row.status} and this code has no way to run it")
                except SagaConflict:
                    # Another runner claimed this transition. Its work is the
                    # work; this call reports where the saga got to.
                    break

            final = self.store._get_locked(workflow_id)
            if final.status not in TERMINAL_SAGA_STATES and final.status not in (
                    SAGA_AWAITING_APPROVAL, SAGA_RUNNING):
                raise SagaError(
                    f"workflow {workflow_id!r} is {final.status} after the advance loop: "
                    "it neither finished nor paused")
            snapshot = self.snapshot(workflow_id)
            token = self._issued.pop(workflow_id, None)
            if token is not None and include_token:
                snapshot["approval_token"] = token
            return snapshot

    def cancel(self, workflow_id: str, *, reason: str = "",
               requester: str = "owner") -> Dict[str, Any]:
        """Stop a saga that has not finished, and record what it had already done.

        Cancellation is neither a failure nor a completion, and the three are easy to
        confuse in a receipt: a cancelled saga whose first step sent an email has done
        the send. So this never rewrites history - the steps that succeeded stay
        succeeded - and it never pretends the later ones ran: they stay ``PENDING`` and
        the snapshot's ``partial`` block names them as not run.

        A saga cancelled while a step is inside ``execute()`` is the one case that
        cannot be answered: the store has the write-ahead ``RUNNING`` row and nothing
        else, so whether the side effect happened is unknown. That is recorded as
        ``NEEDS_MANUAL_REVIEW`` with ``execution_uncertain`` true, not as a clean
        cancellation - guessing either way is how a double send gets recorded as "did
        not run" or a lost one as "done".
        """
        with self.store.lock:
            row = self.store._get_locked(workflow_id)
            if row is None:
                raise SagaError(f"no saga {workflow_id!r}")
            if row.status in TERMINAL_SAGA_STATES:
                snapshot = self.snapshot(workflow_id)
                snapshot["cancelled"] = {
                    "cancelled": False,
                    "reason": f"the saga had already finished as {row.status}; nothing "
                              "was changed"}
                return snapshot
            running = [step for step in row.steps if step.status == STEP_RUNNING]
            note = str(reason or "").strip()
            if running:
                index = running[0].step_index
                text = (f"cancelled by {requester} while step {index} was running: "
                        "whether it executed cannot be told from the store"
                        + (f" ({note})" if note else ""))
                self.store.transition(
                    workflow_id, expect_status=row.status, expect_version=row.version,
                    new_status=SAGA_NEEDS_MANUAL_REVIEW, event="saga_cancelled_uncertain",
                    decision="deny", detail=text, step_index=index,
                    saga_fields={"error_text": text})
            else:
                text = f"cancelled by {requester}" + (f": {note}" if note else "")
                self.store.transition(
                    workflow_id, expect_status=row.status, expect_version=row.version,
                    new_status=SAGA_CANCELLED, event="saga_cancelled",
                    decision="deny", detail=text,
                    saga_fields={"error_text": text})
            snapshot = self.snapshot(workflow_id)
            snapshot["cancelled"] = {"cancelled": True,
                                     "execution_uncertain": bool(running),
                                     "reason": text}
            self._issued.pop(workflow_id, None)
            return snapshot

    def retry_compensation(self, workflow_id: str, spec: Optional[SagaSpec] = None) -> Dict[str, Any]:
        """Retry compensation only; forward steps are never run again."""
        with self.store.lock:
            row = self.store._get_locked(workflow_id)
            if row is None:
                raise SagaError(f"no saga {workflow_id!r}")
            if row.status != SAGA_COMPENSATION_FAILED:
                raise SagaError(
                    f"workflow {workflow_id!r} is {row.status}; only a saga whose "
                    "compensation failed can retry it")
            active = self._spec_for(workflow_id, row, spec)
            self._retrying[workflow_id] = set()
            try:
                self.store.transition(
                    workflow_id, expect_status=row.status, expect_version=row.version,
                    new_status=SAGA_COMPENSATING, event="compensation_retry",
                    decision="allow",
                    detail="an operator asked for the failed compensators to run again")
                return self.resume(workflow_id, active)
            finally:
                # Whatever ends the retry - a conflict, a shutdown, a bug - the
                # retry state must not outlive the call, or the next plain resume
                # would inherit it and re-run a compensator nobody asked it to.
                self._retrying.pop(workflow_id, None)

    def resolve_manual(self, workflow_id: str, step_index: int, outcome: str,
                       operator_note: str = "", spec: Optional[SagaSpec] = None) -> Dict[str, Any]:
        """The operator's answer for a step that halted for a person.

        ``outcome`` is ``"succeeded"`` (the side effect did happen) or
        ``"failed"`` (it did not). Anything else is refused, and the note is
        redacted before it is written.
        """
        if outcome not in ("succeeded", "failed"):
            raise SagaValidationError(
                f"{outcome!r} is not an outcome; use 'succeeded' or 'failed'")
        with self.store.lock:
            row = self.store._get_locked(workflow_id)
            if row is None:
                raise SagaError(f"no saga {workflow_id!r}")
            if row.status != SAGA_NEEDS_MANUAL_REVIEW:
                raise SagaError(f"workflow {workflow_id!r} is {row.status}, not waiting on a person")
            step_row = row.step(int(step_index))
            if step_row is None or step_row.status != STEP_NEEDS_MANUAL_REVIEW:
                raise SagaError(f"step {step_index} is not waiting on a person")
            active = self._spec_for(workflow_id, row, spec)
            note = self.store._clean(operator_note)
            if outcome == "succeeded":
                self.store.transition(
                    workflow_id, expect_status=row.status, expect_version=row.version,
                    new_status=SAGA_RUNNING, event="step_resolved_manual", decision="allow",
                    detail=f"a person said step {step_index} succeeded: {note}",
                    step_index=int(step_index),
                    saga_fields={"current_step_index": int(step_index),
                                 "pivot_passed": 1 if (active.steps[int(step_index)].compensate
                                                       is None or row.pivot_passed) else 0},
                    step_fields={"status": STEP_SUCCEEDED, "finished_at": self.clock(),
                                 "error_text": ""})
            else:
                self.store.transition(
                    workflow_id, expect_status=row.status, expect_version=row.version,
                    new_status=SAGA_COMPENSATING, event="step_resolved_manual",
                    decision="deny",
                    detail=f"a person said step {step_index} failed: {note}",
                    step_index=int(step_index),
                    saga_fields={"current_step_index": int(step_index)},
                    step_fields={"status": STEP_FAILED, "finished_at": self.clock()})
        return self.resume(workflow_id, self._specs.get(workflow_id))

    # --------------------------------------------------------------- internals
    def _spec_for(self, workflow_id: str, row: SagaRow,
                  spec: Optional[SagaSpec]) -> SagaSpec:
        if spec is None:
            spec = self._specs.get(workflow_id)
        if spec is None:
            raise SagaValidationError(
                f"no spec for {workflow_id!r}: pass the SagaSpec the saga was created with")
        stored = tuple(step.step_name for step in row.steps)
        if tuple(spec.names) != stored:
            raise SagaValidationError(
                "the spec is not the one this saga was created with: "
                f"{tuple(spec.names)} against {stored}")
        self._specs[workflow_id] = spec
        return spec

    def _binding(self, step: SagaStep, context: Dict[str, Any], index: int) -> ActionBinding:
        if step.binding_for is None:
            raise SagaValidationError(f"step {step.name!r} needs binding_for")
        binding = step.binding_for(dict(context))
        if not isinstance(binding, ActionBinding):
            raise SagaValidationError(
                f"step {step.name!r}: binding_for has to return an ActionBinding")
        return binding

    def _context_digest(self, context: Dict[str, Any]) -> str:
        import hashlib
        return hashlib.sha256(_json_bytes(context, name="context").encode("utf-8")).hexdigest()

    def _advance_locked(self, row: SagaRow, spec: SagaSpec) -> None:
        index = row.current_step_index
        if index >= len(spec.steps):
            self.store.transition(
                row.workflow_id, expect_status=row.status, expect_version=row.version,
                new_status=SAGA_COMPLETED, event="saga_completed", decision="allow",
                detail=f"{len(spec.steps)} steps", saga_fields={"current_step_index": index})
            return
        step = spec.steps[index]
        step_row = row.step(index)
        if step_row is None:
            raise SagaError(f"step {index} has no row")
        if step_row.status == STEP_PENDING:
            if step.requires_approval:
                self._pause_locked(row, step, index)
            else:
                self._execute_locked(row, spec, index, claimed=False)
            return
        if step_row.status == STEP_AWAITING_APPROVAL:
            self._approval_locked(row, spec)
            return
        if step_row.status == STEP_RUNNING:
            age = self.clock() - float(step_row.updated_at or 0.0)
            if age < self.recovery_after_s:
                raise SagaConflict(
                    f"step {index} of {row.workflow_id!r} is running under another runner")
            # Older than the window, so the runner that claimed it is gone as far
            # as anything here can tell - and that is all a clock can tell. It is
            # not evidence that the step did nothing, so this never runs the step
            # again on the strength of a timer: a second runner re-executing a step
            # that a live one is still inside is a double send or a double spend,
            # and the cost of asking a person is a pause.
            self._abandon_locked(row, spec, index, step_row)
            return
        if step_row.status in (STEP_SUCCEEDED, STEP_SKIPPED):
            self.store.transition(
                row.workflow_id, expect_status=row.status, expect_version=row.version,
                new_status=SAGA_RUNNING, event="step_already_done", decision="allow",
                detail=f"step {index} was {step_row.status}", step_index=index,
                saga_fields={"current_step_index": index + 1})
            return
        raise SagaError(f"step {index} is {step_row.status} and the saga is {row.status}")

    def _pause_locked(self, row: SagaRow, step: SagaStep, index: int) -> None:
        binding = self._binding(step, row.context(), index)
        approval = self.store.gate.issue(binding, workflow_id=row.workflow_id,
                                         step_index=index, ttl_s=step.approval_ttl_s)
        self._issued[row.workflow_id] = approval.token
        self.store.transition(
            row.workflow_id, expect_status=row.status, expect_version=row.version,
            new_status=SAGA_AWAITING_APPROVAL, event="step_awaiting_approval",
            decision="pending", detail=f"{binding.operation} {binding.target}".strip(),
            step_index=index, saga_fields={"current_step_index": index},
            step_fields={"status": STEP_AWAITING_APPROVAL,
                         "approval_token_ref": token_reference(approval.token),
                         "input_digest": binding.digest()})

    def _approval_locked(self, row: SagaRow, spec: SagaSpec) -> None:
        index = row.current_step_index
        step = spec.steps[index]
        step_row = row.step(index)
        if step_row is None:
            raise SagaError(f"step {index} has no row")
        binding = self._binding(step, row.context(), index)
        if binding.digest() != step_row.input_digest:
            # The action changed under an approval granted for a different one.
            self._fail_locked(row, spec, index,
                              "the action changed after the approval was issued for it",
                              step_row)
            return
        state = self.store.gate.describe(binding, token_ref=step_row.approval_token_ref)
        if state == "pending":
            return  # still waiting: not a failure, not a run
        if state == "granted":
            try:
                self.store.transition(
                    row.workflow_id, expect_status=row.status, expect_version=row.version,
                    new_status=SAGA_RUNNING, event="step_authorized", decision="allow",
                    detail=f"{binding.operation} {binding.target}".strip(), step_index=index,
                    step_fields={"status": STEP_RUNNING,
                                 "attempt_count": step_row.attempt_count + 1,
                                 "started_at": self.clock()},
                    consume=(self.store.gate, binding, step_row.approval_token_ref))
            except SagaConflict as exc:
                self._fail_locked(row, spec, index,
                                  f"the approval could not be spent: {exc}", step_row)
                return
            fresh = self.store._get_locked(row.workflow_id)
            self._execute_locked(fresh, spec, index, claimed=True)
            return
        self._fail_locked(row, spec, index, f"the approval was {state}", step_row)

    def _fail_locked(self, row: SagaRow, spec: SagaSpec, index: int, reason: str,
                     step_row: StepRow, status: str = STEP_FAILED) -> None:
        pivot = any(spec.steps[position].compensate is None
                    and row.step(position) is not None
                    and row.step(position).status == STEP_SUCCEEDED
                    for position in range(index))
        self.store.transition(
            row.workflow_id, expect_status=row.status, expect_version=row.version,
            new_status=SAGA_COMPENSATING, event="step_failed", decision="deny",
            detail=reason, step_index=index,
            saga_fields={"current_step_index": index,
                         "pivot_passed": 1 if (pivot or row.pivot_passed) else 0},
            step_fields={"status": status, "error_text": self.store._clean(reason),
                         "finished_at": self.clock()})

    def _execute_locked(self, row: SagaRow, spec: SagaSpec, index: int, *,
                        claimed: bool) -> None:
        step = spec.steps[index]
        if not claimed:
            digest = self._context_digest(row.context())
            step_row = row.step(index)
            self.store.transition(
                row.workflow_id, expect_status=row.status, expect_version=row.version,
                new_status=SAGA_RUNNING, event="step_started", decision="allow",
                detail=step.name, step_index=index,
                saga_fields={"current_step_index": index},
                step_fields={"status": STEP_RUNNING,
                             "attempt_count": (step_row.attempt_count if step_row else 0) + 1,
                             "input_digest": digest, "started_at": self.clock()})
        while True:
            row = self.store._get_locked(row.workflow_id)
            step_row = row.step(index)
            try:
                # The stamp this runner keeps on the row while the work runs is
                # what makes a second runner's abandonment a fact rather than a
                # guess: a step is only abandoned once its own heartbeat has been
                # quiet for a whole lease.
                heartbeat = _StepHeartbeat(
                    self.store.path, row.workflow_id, index,
                    interval_s=max(1.0, self.recovery_after_s / 3.0), clock=self.clock)
                with heartbeat:
                    if step.requires_approval:
                        # The approval was spent a moment ago, for this binding. The
                        # step's plugin gets a receipt for it, and only for as long
                        # as this call: it is not stored, so a restart cannot replay
                        # it.
                        from core.agents.orchestrator import receipt_for

                        digest = self._binding(step, row.context(), index).digest()
                        with receipt_for(digest, f"saga step {step.name}"):
                            outcome = step.execute(dict(row.context()))
                    else:
                        outcome = step.execute(dict(row.context()))
            except Exception as exc:  # noqa: BLE001 - a step may raise anything
                reason = self.store._clean(f"{type(exc).__name__}: {exc}")
                retryable = (step.idempotent and bool(step.retryable(exc))
                             and step_row.attempt_count <= step.max_retries)
                if retryable:
                    self.sleep(min(0.05 * step_row.attempt_count, 1.0))
                    self.store.transition(
                        row.workflow_id, expect_status=row.status,
                        expect_version=row.version, new_status=SAGA_RUNNING,
                        event="step_retrying", decision="deny",
                        detail=f"attempt {step_row.attempt_count} failed: {reason}",
                        step_index=index,
                        step_fields={"attempt_count": step_row.attempt_count + 1,
                                     "error_text": reason})
                    continue
                if step.halts_on_raise:
                    # This step writes something that cannot be re-run, so a raise
                    # is the same fact a crash is: it started, and nothing here can
                    # say whether the write landed before it stopped. A person is
                    # asked instead of the saga deciding it did nothing and
                    # compensating over the top of a half-done write.
                    self._halt_locked(row, spec, index, reason, step_row)
                    return
                self._fail_locked(row, spec, index, reason, step_row)
                return
            if outcome is None:
                outcome = {}
            if not isinstance(outcome, dict):
                self._fail_locked(row, spec, index,
                                  f"execute returned {type(outcome).__name__}, not a dict",
                                  step_row)
                return
            try:
                result_json = _json_bytes(outcome, name=f"step {index} result",
                                          clean=self.store._clean)
            except SagaValidationError as exc:
                self._fail_locked(row, spec, index, str(exc), step_row)
                return
            pivot = step.compensate is None
            self.store.transition(
                row.workflow_id, expect_status=row.status, expect_version=row.version,
                new_status=SAGA_RUNNING, event="step_succeeded", decision="allow",
                detail=step.name, step_index=index,
                saga_fields={"current_step_index": index + 1,
                             "pivot_passed": 1 if (pivot or row.pivot_passed) else 0},
                step_fields={"status": STEP_SUCCEEDED, "result_json": result_json,
                             "finished_at": self.clock(), "error_text": ""})
            return

    def _halt_locked(self, row: SagaRow, spec: SagaSpec, index: int, reason: str,
                     step_row: StepRow) -> None:
        """Stop for a person, because the step may have done part of its work."""
        step = spec.steps[index]
        self.store.transition(
            row.workflow_id, expect_status=row.status, expect_version=row.version,
            new_status=SAGA_NEEDS_MANUAL_REVIEW, event="step_raised_while_running",
            decision="deny",
            detail=(f"step {index} ({step.name}) raised and it is not idempotent, so it "
                    f"may have done part of its work: {reason}"),
            step_index=index,
            saga_fields={"current_step_index": index},
            step_fields={"status": STEP_NEEDS_MANUAL_REVIEW,
                         "error_text": self.store._clean(reason),
                         "finished_at": self.clock()})

    def _abandon_locked(self, row: SagaRow, spec: SagaSpec, index: int,
                        step_row: StepRow) -> None:
        """Stop for a person when the runner that claimed a step is gone.

        The step may have done its work, part of it, or none of it, and only a
        person can say which. Re-running it on a timeout would be a guess with a
        double effect at the end of it.
        """
        step = spec.steps[index]
        self.store.transition(
            row.workflow_id, expect_status=row.status, expect_version=row.version,
            new_status=SAGA_NEEDS_MANUAL_REVIEW, event="step_recovery_halted",
            decision="deny",
            detail=(f"step {index} ({step.name}) was claimed by a runner that has not "
                    f"updated it for longer than {self.recovery_after_s:g}s, so it was "
                    "neither re-run nor skipped: a person has to say whether it happened"),
            step_index=index,
            step_fields={"status": STEP_NEEDS_MANUAL_REVIEW,
                         "finished_at": self.clock()})

    def _compensate_locked(self, row: SagaRow, spec: SagaSpec) -> None:
        # A compensator that failed is retried only when an operator asked for it
        # (retry_compensation); the ordinary drain would otherwise loop on it for
        # ever instead of draining the steps before it.
        # A step left COMPENSATING by a dead process is the first thing to deal
        # with: skipping it is how a crashed compensation reported a clean undo.
        stuck = [step for step in row.steps if step.status == STEP_COMPENSATING]
        if stuck:
            self._recover_compensating_locked(row, spec, stuck[0])
            return
        wanted = {STEP_SUCCEEDED}
        attempted = self._retrying.get(row.workflow_id)
        if attempted is not None:
            wanted.add(STEP_COMPENSATION_FAILED)
        pending = [step for step in row.steps
                   if step.status in wanted
                   and spec.steps[step.step_index].compensate is not None
                   and step.step_index not in (attempted or set())]
        if not pending:
            self._finish_compensation_locked(row, spec)
            return
        target = max(pending, key=lambda step: step.step_index)
        if attempted is not None:
            attempted.add(target.step_index)
        step = spec.steps[target.step_index]
        self.store.transition(
            row.workflow_id, expect_status=row.status, expect_version=row.version,
            new_status=SAGA_COMPENSATING, event="step_compensating", decision="allow",
            detail=step.name, step_index=target.step_index,
            step_fields={"status": STEP_COMPENSATING})
        row = self.store._get_locked(row.workflow_id)
        try:
            outcome = step.compensate(dict(row.context()), target.result())
            if outcome is None:
                outcome = {}
            if not isinstance(outcome, dict):
                raise SagaValidationError(
                    f"compensate returned {type(outcome).__name__}, not a dict")
            comp_json = _json_bytes(outcome, name=f"step {target.step_index} compensation",
                                    clean=self.store._clean)
        except Exception as exc:  # noqa: BLE001 - a compensator may raise anything
            reason = self.store._clean(f"{type(exc).__name__}: {exc}")
            self.store.transition(
                row.workflow_id, expect_status=row.status, expect_version=row.version,
                new_status=SAGA_COMPENSATING, event="step_compensation_failed",
                decision="deny", detail=reason, step_index=target.step_index,
                step_fields={"status": STEP_COMPENSATION_FAILED, "error_text": reason,
                             "finished_at": self.clock()})
            return
        self.store.transition(
            row.workflow_id, expect_status=row.status, expect_version=row.version,
            new_status=SAGA_COMPENSATING, event="step_compensated", decision="allow",
            detail=step.name, step_index=target.step_index,
            step_fields={"status": STEP_COMPENSATED, "comp_result_json": comp_json,
                         "finished_at": self.clock()})

    def _finish_compensation_locked(self, row: SagaRow, spec: SagaSpec) -> None:
        failed = [step for step in row.steps if step.status == STEP_COMPENSATION_FAILED]
        if failed:
            # A failed compensator outranks a pivot: the saga is not merely
            # past a point of no return, some of the undo did not happen.
            status = SAGA_COMPENSATION_FAILED
            event = "saga_compensation_failed"
            detail = (f"{len(failed)} compensator(s) failed"
                      + (", and the saga is past a pivot" if row.pivot_passed else ""))
        elif row.pivot_passed:
            status = SAGA_FAILED_AFTER_PIVOT
            event = "saga_failed_after_pivot"
            detail = "the steps before the pivot were undone; the pivot step itself cannot be"
        else:
            status = SAGA_COMPENSATED
            event = "saga_compensated"
            detail = "every step that succeeded was undone"
        self.store.transition(
            row.workflow_id, expect_status=row.status, expect_version=row.version,
            new_status=status, event=event, decision="allow" if status == SAGA_COMPENSATED else "deny",
            detail=detail, saga_fields={"current_step_index": row.current_step_index})
        self._retrying.pop(row.workflow_id, None)

    def _recover_compensating_locked(self, row: SagaRow, spec: SagaSpec,
                                     step: StepRow) -> None:
        """A compensator was interrupted: say so, never skip it.

        Whether the undo happened is not something this code can see, so the step
        is marked COMPENSATION_FAILED - the saga can then never claim it was
        compensated - and an operator can retry it with ``retry_compensation()``.
        """
        age = self.clock() - float(step.updated_at or 0.0)
        if age < self.recovery_after_s:
            raise SagaConflict(
                f"step {step.step_index} is compensating under another runner")
        self.store.transition(
            row.workflow_id, expect_status=row.status, expect_version=row.version,
            new_status=SAGA_COMPENSATING, event="compensation_recovery",
            decision="deny",
            detail=(f"step {step.step_index} ({step.step_name}) was compensating when the "
                    "process stopped, so whether its undo happened is unknown; it is "
                    "marked failed rather than skipped"),
            step_index=step.step_index,
            step_fields={"status": STEP_COMPENSATION_FAILED,
                         "error_text": self.store._clean(
                             "the compensator was interrupted; whether it ran is unknown")})
