"""4C-4: the durable saga orchestrator.

Every test here drives the real store, the real gate and the real audit log on a
temporary SQLite file: no doubles for the parts that decide whether work happens.
The lessons of the earlier reviews are applied on the first pass - a test name
has to match what its body runs, a concurrency test does all of its work inside
the pool and counts per step, and a redaction test reads the main file, the
``-wal`` and the ``-shm``, before and after close.
"""
from __future__ import annotations

import concurrent.futures
import json
import sqlite3
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.approval import ActionBinding, AuditLog, DurableApprovalGate
from core.saga import (
    SAGA_AWAITING_APPROVAL,
    SAGA_COMPENSATED,
    SAGA_COMPENSATION_FAILED,
    SAGA_COMPLETED,
    SAGA_FAILED_AFTER_PIVOT,
    SAGA_NEEDS_MANUAL_REVIEW,
    STEP_AWAITING_APPROVAL,
    STEP_COMPENSATED,
    STEP_COMPENSATION_FAILED,
    STEP_FAILED,
    STEP_NEEDS_MANUAL_REVIEW,
    STEP_PENDING,
    STEP_SKIPPED,
    STEP_SUCCEEDED,
    SagaConflict,
    SagaError,
    SagaOrchestrator,
    SagaSpec,
    SagaStep,
    SagaStore,
    SagaValidationError,
    MAX_JSON_BYTES,
)
from core.secrets import SecretRedactor


class SagaFixture(unittest.TestCase):
    """A store, an orchestrator and a clock the test owns."""

    def setUp(self) -> None:
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.root = Path(self._dir.name)
        self.now = 1_000_000.0
        self.sleeps: List[float] = []
        self.store = self.open_store()
        self.orch = SagaOrchestrator(self.store, clock=self.clock, sleep=self.sleeps.append,
                                     recovery_after_s=30.0)

    def clock(self) -> float:
        return self.now

    def open_store(self, name: str = "saga.db", **kwargs: Any) -> SagaStore:
        store = SagaStore(self.root / name, clock=self.clock, **kwargs)
        self.addCleanup(store.close)
        return store

    def open_orch(self, store: SagaStore, **kwargs: Any) -> SagaOrchestrator:
        return SagaOrchestrator(store, clock=self.clock, sleep=self.sleeps.append, **kwargs)

    def step(self, name: str, *, calls: Optional[List[Any]] = None, fail: bool = False,
             compensate: bool = True, **kwargs: Any) -> SagaStep:
        calls = calls if calls is not None else []

        def execute(context: Dict[str, Any]) -> Dict[str, Any]:
            calls.append(("run", name))
            if fail:
                raise RuntimeError(f"{name} failed")
            return {"did": name}

        def undo(context: Dict[str, Any], result: Dict[str, Any]) -> Dict[str, Any]:
            calls.append(("undo", name))
            return {"undone": name}

        # A pivot here is a step that cannot be undone, so it also declares that a
        # raise from it has to go to a person: the engine refuses a step that says
        # none of the three, and a fixture that built one would be pinning the hole.
        kwargs.setdefault("halts_on_raise", not compensate)
        return SagaStep(name=name, execute=execute,
                        compensate=undo if compensate else None, **kwargs)

    def audit_entries(self) -> List[Dict[str, Any]]:
        return self.store.audit.entries()


class TestValidation(SagaFixture):
    """Everything refused before a single row is written."""

    def test_an_empty_step_list_is_refused(self):
        with self.assertRaises(SagaValidationError):
            SagaSpec("empty", ())

    def test_a_duplicate_step_name_is_refused(self):
        with self.assertRaises(SagaValidationError) as caught:
            SagaSpec("dup", (self.step("a"), self.step("a")))
        self.assertIn("twice", str(caught.exception))

    def test_a_step_without_execute_is_refused(self):
        with self.assertRaises(SagaValidationError):
            SagaStep(name="a", execute=None)  # type: ignore[arg-type]

    def test_a_step_that_needs_approval_without_a_binding_is_refused(self):
        with self.assertRaises(SagaValidationError) as caught:
            SagaStep(name="pay", execute=lambda ctx: {}, requires_approval=True)
        self.assertIn("binding_for", str(caught.exception))

    def test_bad_ttl_values_are_refused(self):
        for value in (True, float("nan"), float("inf"), 0, -1, "60"):
            with self.subTest(value=value):
                with self.assertRaises(SagaValidationError) as caught:
                    # idempotent, so the TTL rule is the only one that can fire:
                    # otherwise a step that declares nothing would be refused for
                    # that reason and this test would prove nothing about the TTL.
                    SagaStep(name="a", execute=lambda ctx: {}, idempotent=True,
                             approval_ttl_s=value)
                self.assertIn("approval_ttl_s", str(caught.exception))

    def test_a_negative_or_boolean_retry_count_is_refused(self):
        for value in (-1, True, "2", 1.5):
            with self.subTest(value=value):
                with self.assertRaises(SagaValidationError) as caught:
                    SagaStep(name="a", execute=lambda ctx: {}, idempotent=True,
                             max_retries=value)
                self.assertIn("max_retries", str(caught.exception))

    def test_a_step_that_is_not_idempotent_cannot_ask_for_retries(self):
        with self.assertRaises(SagaValidationError) as caught:
            SagaStep(name="a", execute=lambda ctx: {}, max_retries=3)
        self.assertIn("cannot retry", str(caught.exception))

    def test_a_non_boolean_idempotent_flag_is_refused(self):
        with self.assertRaises(SagaValidationError):
            SagaStep(name="a", execute=lambda ctx: {}, idempotent=1)  # type: ignore[arg-type]

    def test_nan_and_infinity_in_the_initial_context_are_refused(self):
        spec = SagaSpec("s", (self.step("a"),))
        for value in (float("nan"), float("inf")):
            with self.subTest(value=value):
                with self.assertRaises(SagaValidationError):
                    self.orch.create("wf", spec, {"amount": value})

    def test_an_oversized_context_is_refused(self):
        spec = SagaSpec("s", (self.step("a"),))
        with self.assertRaises(SagaValidationError) as caught:
            self.orch.create("wf", spec, {"blob": "x" * (MAX_JSON_BYTES + 10)})
        self.assertIn("byte cap", str(caught.exception))

    def test_a_duplicate_workflow_id_is_refused_without_overwriting(self):
        spec = SagaSpec("s", (self.step("a"),))
        self.orch.create("wf", spec, {"first": True})
        with self.assertRaises(SagaError):
            self.orch.create("wf", spec, {"second": True})
        self.assertEqual(self.store.get("wf").context(), {"first": True})

    def test_a_different_spec_cannot_resume_a_saga(self):
        spec = SagaSpec("s", (self.step("a"), self.step("b")))
        self.orch.create("wf", spec, {})
        other = SagaSpec("s", (self.step("a"), self.step("c")))
        fresh = self.open_orch(self.store)
        with self.assertRaises(SagaValidationError) as caught:
            fresh.resume("wf", other)
        self.assertIn("not the one", str(caught.exception))

    def test_resuming_a_saga_with_no_spec_at_all_is_refused(self):
        spec = SagaSpec("s", (self.step("a"),))
        self.orch.create("wf", spec, {})
        fresh = self.open_orch(self.store)
        with self.assertRaises(SagaValidationError):
            fresh.resume("wf")


class TestHappyPath(SagaFixture):
    def test_a_three_step_saga_completes_and_the_chain_verifies(self):
        calls: List[Any] = []
        spec = SagaSpec("three", (self.step("a", calls=calls), self.step("b", calls=calls),
                                  self.step("c", calls=calls)))
        self.orch.create("wf", spec, {"order": 7})
        snapshot = self.orch.resume("wf", include_token=True)
        self.assertEqual(snapshot["status"], SAGA_COMPLETED)
        self.assertEqual([step["status"] for step in snapshot["steps"]],
                         [STEP_SUCCEEDED] * 3)
        self.assertEqual(calls, [("run", "a"), ("run", "b"), ("run", "c")])
        ok, why = self.store.audit.verify_chain()
        self.assertTrue(ok, why)

    def test_every_step_event_carries_its_workflow_and_its_step_index(self):
        spec = SagaSpec("three", (self.step("a"), self.step("b"), self.step("c")))
        self.orch.create("wf", spec, {})
        self.orch.resume("wf", include_token=True)
        step_events = [entry for entry in self.audit_entries() if entry["step_index"] is not None]
        for entry in step_events:
            self.assertEqual(entry["workflow_id"], "wf", entry["event"])
        succeeded = [entry for entry in step_events if entry["event"] == "step_succeeded"]
        self.assertEqual([entry["step_index"] for entry in succeeded], [0, 1, 2])
        started = [entry for entry in step_events if entry["event"] == "step_started"]
        self.assertEqual([entry["step_index"] for entry in started], [0, 1, 2])

    def test_a_saga_completes_across_a_restart(self):
        calls: List[Any] = []
        spec = SagaSpec("two", (self.step("a", calls=calls), self.step("b", calls=calls)))
        self.orch.create("wf", spec, {})
        # The process that created the saga is gone before any step runs.
        fresh_store = self.open_store("saga.db")
        fresh = self.open_orch(fresh_store)
        snapshot = fresh.resume("wf", spec, include_token=True)
        self.assertEqual(snapshot["status"], SAGA_COMPLETED)
        self.assertEqual(calls, [("run", "a"), ("run", "b")])
        ok, why = fresh_store.audit.verify_chain()
        self.assertTrue(ok, why)

    def test_the_snapshot_carries_the_audit_head(self):
        spec = SagaSpec("one", (self.step("a"),))
        self.orch.create("wf", spec, {})
        snapshot = self.orch.resume("wf", include_token=True)
        seq, entry_hash = snapshot["audit_head"]
        self.assertGreaterEqual(seq, 3)  # created, started, succeeded, completed
        self.assertEqual(len(entry_hash), 64)


class TestCompensation(SagaFixture):
    def test_compensation_runs_in_reverse_order_and_skips_what_never_ran(self):
        calls: List[Any] = []
        spec = SagaSpec("three", (self.step("a", calls=calls), self.step("b", calls=calls),
                                  self.step("c", calls=calls, fail=True)))
        self.orch.create("wf", spec, {})
        snapshot = self.orch.resume("wf", include_token=True)
        self.assertEqual(snapshot["status"], SAGA_COMPENSATED)
        self.assertEqual([call for call in calls if call[0] == "undo"],
                         [("undo", "b"), ("undo", "a")])
        self.assertEqual([step["status"] for step in snapshot["steps"]],
                         [STEP_COMPENSATED, STEP_COMPENSATED, STEP_FAILED])

    def test_a_step_that_never_ran_is_not_compensated(self):
        calls: List[Any] = []
        spec = SagaSpec("three", (self.step("a", calls=calls, fail=True),
                                  self.step("b", calls=calls), self.step("c", calls=calls)))
        self.orch.create("wf", spec, {})
        snapshot = self.orch.resume("wf", include_token=True)
        self.assertEqual(snapshot["status"], SAGA_COMPENSATED)
        self.assertEqual([call for call in calls if call[0] == "undo"], [])
        self.assertEqual([step["status"] for step in snapshot["steps"]],
                         [STEP_FAILED, STEP_PENDING, STEP_PENDING])


class TestPivot(SagaFixture):
    def test_a_failure_after_a_pivot_is_never_reported_as_compensated(self):
        calls: List[Any] = []
        spec = SagaSpec("pivot", (self.step("a", calls=calls),
                                  self.step("ship", calls=calls, compensate=False),
                                  self.step("c", calls=calls, fail=True)))
        self.orch.create("wf", spec, {})
        snapshot = self.orch.resume("wf", include_token=True)
        self.assertEqual(snapshot["status"], SAGA_FAILED_AFTER_PIVOT)
        self.assertTrue(snapshot["pivot_passed"])
        self.assertEqual([call for call in calls if call[0] == "undo"], [("undo", "a")])
        self.assertEqual(snapshot["steps"][1]["status"], STEP_SUCCEEDED)

    def test_a_pivot_that_fails_itself_stops_for_a_person_before_compensating(self):
        # A pivot cannot be undone, so a raise from it may have left a write behind:
        # the saga halts and a person says whether it happened, instead of marking it
        # failed and compensating the steps before it over the top of a half-done one.
        calls: List[Any] = []
        spec = SagaSpec("pivot", (self.step("a", calls=calls),
                                  self.step("ship", calls=calls, compensate=False, fail=True)))
        self.orch.create("wf", spec, {})
        snapshot = self.orch.resume("wf", include_token=True)
        self.assertEqual(snapshot["status"], SAGA_NEEDS_MANUAL_REVIEW)
        self.assertEqual(snapshot["steps"][1]["status"], "NEEDS_MANUAL_REVIEW")
        self.assertEqual([call for call in calls if call[0] == "undo"], [],
                         "the step before a possibly-landed write was compensated")


class TestCompensatorFailure(SagaFixture):
    def failing_compensator(self, calls: List[Any], name: str) -> SagaStep:
        def execute(context: Dict[str, Any]) -> Dict[str, Any]:
            calls.append(("run", name))
            return {"did": name}

        def undo(context: Dict[str, Any], result: Dict[str, Any]) -> Dict[str, Any]:
            calls.append(("undo", name))
            raise RuntimeError(f"{name} cannot be undone")

        return SagaStep(name=name, execute=execute, compensate=undo)

    def test_a_failed_compensator_drains_the_earlier_steps_and_reports_it(self):
        calls: List[Any] = []
        spec = SagaSpec("mixed", (self.step("a", calls=calls),
                                  self.failing_compensator(calls, "b"),
                                  self.step("c", calls=calls, fail=True)))
        self.orch.create("wf", spec, {})
        snapshot = self.orch.resume("wf", include_token=True)
        self.assertEqual(snapshot["status"], SAGA_COMPENSATION_FAILED)
        self.assertEqual([call for call in calls if call[0] == "undo"],
                         [("undo", "b"), ("undo", "a")],
                         "the drain continues past the compensator that failed")
        self.assertEqual(snapshot["steps"][1]["status"], STEP_COMPENSATION_FAILED)
        self.assertEqual(snapshot["steps"][0]["status"], STEP_COMPENSATED)
        self.assertIn("cannot be undone", snapshot["steps"][1]["error"])

    def test_a_failed_compensator_outranks_a_pivot_in_the_final_state(self):
        calls: List[Any] = []
        spec = SagaSpec("mixed", (self.failing_compensator(calls, "a"),
                                  self.step("ship", calls=calls, compensate=False),
                                  self.step("c", calls=calls, fail=True)))
        self.orch.create("wf", spec, {})
        snapshot = self.orch.resume("wf", include_token=True)
        self.assertEqual(snapshot["status"], SAGA_COMPENSATION_FAILED)
        self.assertTrue(snapshot["pivot_passed"], "the pivot is still recorded")

    def test_retry_compensation_retries_only_what_is_not_undone(self):
        calls: List[Any] = []
        attempts = {"n": 0}

        def execute(context: Dict[str, Any]) -> Dict[str, Any]:
            calls.append(("run", "a"))
            return {"did": "a"}

        def undo(context: Dict[str, Any], result: Dict[str, Any]) -> Dict[str, Any]:
            attempts["n"] += 1
            calls.append(("undo", "a"))
            if attempts["n"] == 1:
                raise RuntimeError("the first undo fails")
            return {"undone": "a"}

        spec = SagaSpec("retry", (SagaStep(name="a", execute=execute, compensate=undo),
                                  self.step("b", calls=calls, fail=True)))
        self.orch.create("wf", spec, {})
        first = self.orch.resume("wf", include_token=True)
        self.assertEqual(first["status"], SAGA_COMPENSATION_FAILED)
        forward_runs = [call for call in calls if call[0] == "run"]
        second = self.orch.retry_compensation("wf")
        self.assertEqual(second["status"], SAGA_COMPENSATED)
        self.assertEqual([call for call in calls if call[0] == "run"], forward_runs,
                         "retry_compensation ran a forward step again")
        self.assertEqual([step["status"] for step in second["steps"]],
                         [STEP_COMPENSATED, STEP_FAILED])

    def test_retry_compensation_refuses_a_saga_that_did_not_fail(self):
        spec = SagaSpec("one", (self.step("a"),))
        self.orch.create("wf", spec, {})
        self.orch.resume("wf", include_token=True)
        with self.assertRaises(SagaError):
            self.orch.retry_compensation("wf")


class TestCrashRecovery(SagaFixture):
    def leave_running(self, workflow_id: str, step_index: int, *, age: float = 600.0,
                      attempt: int = 1) -> None:
        """Leave a step RUNNING on disk, as a process that died mid-step would."""
        with self.store.lock:
            self.store._db.execute("BEGIN IMMEDIATE")
            self.store._db.execute(
                "UPDATE sagas SET status = 'RUNNING', current_step_index = ?,"
                " version = version + 1 WHERE workflow_id = ?", (step_index, workflow_id))
            self.store._db.execute(
                "UPDATE saga_steps SET status = 'RUNNING', attempt_count = ?, updated_at = ?"
                " WHERE workflow_id = ? AND step_index = ?",
                (attempt, self.now - age, workflow_id, step_index))
            self.store._db.execute("COMMIT")

    def test_a_non_idempotent_step_left_running_halts_for_a_person(self):
        calls: List[Any] = []
        spec = SagaSpec("two", (self.step("a", calls=calls), self.step("b", calls=calls)))
        self.orch.create("wf", spec, {})
        self.leave_running("wf", 0)
        fresh = self.open_orch(self.open_store("saga.db"))
        snapshot = fresh.resume("wf", spec, include_token=True)
        self.assertEqual(snapshot["status"], SAGA_NEEDS_MANUAL_REVIEW)
        self.assertEqual(snapshot["steps"][0]["status"], STEP_NEEDS_MANUAL_REVIEW)
        self.assertEqual(calls, [], "the step was re-executed after a crash")

    def test_a_step_left_running_is_never_run_again_on_the_strength_of_a_clock(self):
        # A timer says the runner is gone. It does not say the step did nothing,
        # and re-running a step a live runner may still be inside is a double
        # effect, so an abandoned step waits for a person.
        calls: List[Any] = []
        spec = SagaSpec("two", (self.step("a", calls=calls, idempotent=True, max_retries=1,
                                          retryable=lambda exc: True),
                                self.step("b", calls=calls)))
        self.orch.create("wf", spec, {})
        self.leave_running("wf", 0)
        fresh = self.open_orch(self.open_store("saga.db"))
        snapshot = fresh.resume("wf", spec, include_token=True)
        self.assertEqual(snapshot["status"], SAGA_NEEDS_MANUAL_REVIEW)
        self.assertEqual(snapshot["steps"][0]["status"], "NEEDS_MANUAL_REVIEW")
        self.assertEqual(calls, [], "a step that may have run was run again")

    def test_a_step_left_running_that_used_its_retries_also_waits_for_a_person(self):
        calls: List[Any] = []
        spec = SagaSpec("two", (self.step("a", calls=calls, idempotent=True, max_retries=1,
                                          retryable=lambda exc: True),
                                self.step("b", calls=calls)))
        self.orch.create("wf", spec, {})
        self.leave_running("wf", 0, attempt=2)
        fresh = self.open_orch(self.open_store("saga.db"))
        snapshot = fresh.resume("wf", spec, include_token=True)
        self.assertEqual(snapshot["status"], SAGA_NEEDS_MANUAL_REVIEW)
        self.assertEqual(calls, [], "a step that is out of retries was run anyway")

    def test_a_running_step_younger_than_the_lease_is_not_a_crash(self):
        # The step is one second old and the lease is thirty: another runner is
        # assumed to hold it, so this call leaves it alone instead of halting it.
        calls: List[Any] = []
        spec = SagaSpec("one", (self.step("a", calls=calls),))
        self.orch.create("wf", spec, {})
        self.leave_running("wf", 0, age=1.0)
        fresh = self.open_orch(self.open_store("saga.db"), recovery_after_s=30.0)
        snapshot = fresh.resume("wf", spec, include_token=True)
        self.assertEqual(snapshot["status"], "RUNNING")
        self.assertEqual(snapshot["steps"][0]["status"], "RUNNING")
        self.assertEqual(calls, [], "a step held by another runner was executed here")

    def test_resolve_manual_succeeded_continues_forward(self):
        calls: List[Any] = []
        spec = SagaSpec("two", (self.step("a", calls=calls), self.step("b", calls=calls)))
        self.orch.create("wf", spec, {})
        self.leave_running("wf", 0)
        fresh = self.open_orch(self.open_store("saga.db"))
        fresh.resume("wf", spec)
        snapshot = fresh.resolve_manual("wf", 0, "succeeded", "checked the bank", spec)
        self.assertEqual(snapshot["status"], SAGA_COMPLETED)
        self.assertEqual(calls, [("run", "b")])
        notes = [entry for entry in self.audit_entries() if entry["event"] == "step_resolved_manual"]
        self.assertIn("checked the bank", notes[-1]["detail"])

    def test_resolve_manual_failed_compensates(self):
        calls: List[Any] = []
        spec = SagaSpec("two", (self.step("a", calls=calls), self.step("b", calls=calls)))
        self.orch.create("wf", spec, {})
        self.leave_running("wf", 0)
        fresh = self.open_orch(self.open_store("saga.db"))
        fresh.resume("wf", spec)
        snapshot = fresh.resolve_manual("wf", 0, "failed", "", spec)
        self.assertEqual(snapshot["status"], SAGA_COMPENSATED)
        self.assertEqual([call for call in calls if call[0] == "undo"], [])

    def test_resolve_manual_refuses_an_outcome_it_does_not_know(self):
        spec = SagaSpec("one", (self.step("a"),))
        self.orch.create("wf", spec, {})
        self.leave_running("wf", 0)
        fresh = self.open_orch(self.open_store("saga.db"))
        fresh.resume("wf", spec)
        for outcome in ("maybe", "", "SUCCEEDED", None):
            with self.subTest(outcome=outcome):
                with self.assertRaises(SagaValidationError):
                    fresh.resolve_manual("wf", 0, outcome, "", spec)


class TestApproval(SagaFixture):
    """The gate and the saga on one file, end to end, including across a restart."""

    def paying_step(self, calls: List[Any], *, ttl: float = 60.0,
                    target: str = "acme") -> SagaStep:
        def execute(context: Dict[str, Any]) -> Dict[str, Any]:
            calls.append(("run", "pay"))
            return {"paid": context.get("amount")}

        return SagaStep(name="pay", execute=execute, requires_approval=True,
                        approval_ttl_s=ttl, compensate=lambda ctx, res: {"refunded": True},
                        binding_for=lambda ctx: ActionBinding("pay", target, "/invoices/7"))

    def paused(self, calls: List[Any], **kwargs: Any) -> Dict[str, Any]:
        spec = SagaSpec("pay", (self.paying_step(calls, **kwargs),))
        self.orch.create("wf", spec, {"amount": 10})
        snapshot = self.orch.resume("wf", include_token=True)
        self.assertEqual(snapshot["status"], SAGA_AWAITING_APPROVAL)
        self.assertEqual(snapshot["steps"][0]["status"], STEP_AWAITING_APPROVAL)
        return snapshot

    def test_a_step_that_needs_approval_pauses_and_hands_back_the_token(self):
        calls: List[Any] = []
        snapshot = self.paused(calls)
        self.assertIn("approval_token", snapshot)
        self.assertEqual(calls, [], "a step that needs approval ran without it")

    def test_a_pending_approval_is_a_no_op(self):
        calls: List[Any] = []
        self.paused(calls)
        again = self.orch.resume("wf")
        self.assertEqual(again["status"], SAGA_AWAITING_APPROVAL)
        self.assertEqual(calls, [])
        self.assertNotIn("approval_token", again, "the token was handed out twice")

    def test_a_granted_approval_is_spent_and_the_step_runs(self):
        calls: List[Any] = []
        snapshot = self.paused(calls)
        self.assertTrue(self.store.gate.grant(snapshot["approval_token"]))
        done = self.orch.resume("wf", include_token=True)
        self.assertEqual(done["status"], SAGA_COMPLETED)
        self.assertEqual(calls, [("run", "pay")])
        binding = ActionBinding("pay", "acme", "/invoices/7")
        self.assertEqual(self.store.gate.describe(binding), "spent_or_revoked")

    def test_a_context_that_changed_under_the_approval_is_refused(self):
        calls: List[Any] = []
        snapshot = self.paused(calls)
        self.assertTrue(self.store.gate.grant(snapshot["approval_token"]))
        # The action the approval was granted for is no longer the action asked
        # for: the target moved after the approval was issued.
        with self.store.lock:
            self.store._db.execute("BEGIN IMMEDIATE")
            self.store._db.execute(
                "UPDATE sagas SET context_json = ? WHERE workflow_id = ?",
                (json.dumps({"amount": 10}), "wf"))
            self.store._db.execute("COMMIT")
        tampered = SagaSpec("pay", (self.paying_step(calls, target="someone-else"),))
        self.orch._specs["wf"] = tampered
        done = self.orch.resume("wf", include_token=True)
        self.assertEqual(calls, [], "the step ran on an approval granted for another action")
        self.assertEqual(done["steps"][0]["status"], STEP_FAILED)
        self.assertIn("changed after the approval", done["steps"][0]["error"])

    def test_a_denied_approval_compensates_with_the_reason(self):
        calls: List[Any] = []
        snapshot = self.paused(calls)
        self.assertTrue(self.store.gate.deny(snapshot["approval_token"], "not today"))
        done = self.orch.resume("wf", include_token=True)
        self.assertEqual(calls, [])
        self.assertEqual(done["steps"][0]["status"], STEP_FAILED)
        self.assertIn("spent_or_revoked", done["steps"][0]["error"])

    def test_an_expired_approval_compensates_with_the_reason(self):
        calls: List[Any] = []
        snapshot = self.paused(calls, ttl=60)
        self.assertTrue(self.store.gate.grant(snapshot["approval_token"]))
        self.now += 61
        done = self.orch.resume("wf", include_token=True)
        self.assertEqual(calls, [])
        self.assertEqual(done["steps"][0]["status"], STEP_FAILED)
        self.assertIn("expired", done["steps"][0]["error"])

    def test_the_token_and_the_nonce_never_reach_the_database(self):
        calls: List[Any] = []
        snapshot = self.paused(calls)
        token = snapshot["approval_token"]
        approval = self.store.gate.get(token)
        self.assertIsNotNone(approval)
        # The gate's own approvals table keeps the token, because that is what a
        # spend matches on. What must never hold it is this layer: the saga rows
        # and the audit log. So the check reads those tables and the log, not the
        # whole file, which would be asserting the gate does not work.
        with self.store.lock:
            stored = [str(row) for row in self.store._db.execute(
                "SELECT * FROM sagas").fetchall()]
            stored += [str(row) for row in self.store._db.execute(
                "SELECT * FROM saga_steps").fetchall()]
            stored += [str(row) for row in self.store._db.execute(
                "SELECT * FROM audit_log").fetchall()]
        joined = "\n".join(stored)
        self.assertNotIn(token, joined, "the raw token reached the saga's own tables")
        self.assertNotIn(approval.nonce, joined, "the nonce reached the saga's own tables")


class TestSharedFileAtomicity(SagaFixture):
    def test_a_failed_audit_write_rolls_back_the_saga_and_the_spend(self):
        calls: List[Any] = []
        step = SagaStep(name="pay", execute=lambda ctx: {"paid": True},
                        requires_approval=True, approval_ttl_s=60,
                        binding_for=lambda ctx: ActionBinding("pay", "acme", "/invoices/7"),
                        compensate=lambda ctx, res: {})
        spec = SagaSpec("pay", (step,))
        self.orch.create("wf", spec, {})
        snapshot = self.orch.resume("wf", include_token=True)
        self.assertTrue(self.store.gate.grant(snapshot["approval_token"]))
        original = self.store.audit._append_locked

        def broken(*args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("the audit log is unavailable")

        self.store.audit._append_locked = broken  # type: ignore[assignment]
        with self.assertRaises(RuntimeError):
            self.orch.resume("wf", include_token=True)
        self.store.audit._append_locked = original  # type: ignore[assignment]
        after = self.orch.get("wf")
        self.assertEqual(after.status, SAGA_AWAITING_APPROVAL,
                         "the saga moved on without its audit entry")
        self.assertEqual(self.store.gate.describe(
            ActionBinding("pay", "acme", "/invoices/7")), "granted",
            "the approval was spent without its audit entry")
        self.assertEqual(calls, [])


class TestTheClaim(SagaFixture):
    def test_a_transition_on_a_stale_version_is_refused(self):
        # The claim is UPDATE ... WHERE status = ? AND version = ?, and the
        # rowcount is the answer: a runner that read version 1 cannot act on a
        # row that is now version 2, even though its own read said otherwise.
        spec = SagaSpec("one", (self.step("a"),))
        self.orch.create("wf", spec, {})
        stale = self.store.get("wf")
        self.store.transition("wf", expect_status=stale.status,
                              expect_version=stale.version, new_status="RUNNING",
                              event="test_claim", decision="allow")
        with self.assertRaises(SagaConflict):
            self.store.transition("wf", expect_status=stale.status,
                                  expect_version=stale.version, new_status="RUNNING",
                                  event="test_claim", decision="allow")
        self.assertEqual(self.store.get("wf").status, "RUNNING")


class TestConcurrency(SagaFixture):
    def test_two_orchestrators_racing_resume_run_each_step_once(self):
        counts: Counter = Counter()

        def make(name: str) -> SagaStep:
            def execute(context: Dict[str, Any]) -> Dict[str, Any]:
                counts[name] += 1
                return {"n": name}

            return SagaStep(name=name, execute=execute, compensate=lambda ctx, res: {})

        spec = SagaSpec("three", (make("a"), make("b"), make("c")))
        self.orch.create("wf", spec, {})
        other = self.open_orch(self.open_store("saga.db"))

        def work(orchestrator: SagaOrchestrator) -> str:
            try:
                return orchestrator.resume("wf", spec)["status"]
            except SagaError as exc:  # a runner that lost the race reports, not raises
                return f"error: {exc}"

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(work, [self.orch, other] * 4))
        self.assertEqual(dict(counts), {"a": 1, "b": 1, "c": 1},
                         f"a step ran more than once: {dict(counts)}")
        self.assertIn(SAGA_COMPLETED, results)
        ok, why = self.store.audit.verify_chain()
        self.assertTrue(ok, why)
        succeeded = [entry for entry in self.audit_entries() if entry["event"] == "step_succeeded"]
        self.assertEqual(len(succeeded), 3, "a step's success was recorded twice")

    def test_parallel_creates_of_one_workflow_id_leave_one_saga(self):
        spec = SagaSpec("one", (self.step("a"),))
        outcomes: List[str] = []

        def create(index: int) -> None:
            store = self.open_store("saga.db")
            orch = self.open_orch(store)
            try:
                orch.create("same", spec, {"index": index})
                outcomes.append("created")
            except SagaError:
                outcomes.append("refused")

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(create, range(8)))
        self.assertEqual(outcomes.count("created"), 1, outcomes)
        self.assertEqual(len(self.store.get("same").steps), 1)


class TestRedaction(SagaFixture):
    def test_a_secret_in_the_context_a_result_and_an_error_never_reaches_the_disk(self):
        secret = "sk-live-abcdefghijklmnopqrstuvwxyz"
        store = self.open_store("redacted.db", redactor=SecretRedactor({"token": secret}))
        orch = self.open_orch(store)

        def first(context: Dict[str, Any]) -> Dict[str, Any]:
            return {"echo": secret}

        def second(context: Dict[str, Any]) -> Dict[str, Any]:
            raise RuntimeError(f"the call with {secret} failed")

        spec = SagaSpec("r", (SagaStep(name="a", execute=first,
                                       compensate=lambda ctx, res: {"undo": secret}),
                              SagaStep(name="b", execute=second,
                                       compensate=lambda ctx, res: {"undo": secret})))
        orch.create("wf", spec, {"token": secret})
        snapshot = orch.resume("wf")
        self.assertEqual(snapshot["status"], SAGA_COMPENSATED)
        with store.lock:
            rows = [str(row) for row in store._db.execute("SELECT * FROM sagas").fetchall()]
            rows += [str(row) for row in store._db.execute("SELECT * FROM saga_steps").fetchall()]
            rows += [str(row) for row in store._db.execute("SELECT * FROM audit_log").fetchall()]
        self.assertNotIn(secret, "\n".join(rows))
        self.assertIn("[REDACTED]", "\n".join(rows))
        for suffix in ("", "-wal", "-shm"):
            path = self.root / f"redacted.db{suffix}"
            if path.exists():
                self.assertNotIn(secret.encode(), path.read_bytes(), path.name)
        store.close()
        for suffix in ("", "-wal", "-shm"):
            path = self.root / f"redacted.db{suffix}"
            if path.exists():
                self.assertNotIn(secret.encode(), path.read_bytes(), f"{path.name} after close")


class TestRetry(SagaFixture):
    def test_a_transient_failure_on_an_idempotent_step_is_retried(self):
        attempts = {"n": 0}

        def execute(context: Dict[str, Any]) -> Dict[str, Any]:
            attempts["n"] += 1
            if attempts["n"] < 3:
                raise TimeoutError("transient")
            return {"ok": True}

        step = SagaStep(name="a", execute=execute, idempotent=True, max_retries=3,
                        retryable=lambda exc: isinstance(exc, TimeoutError))
        spec = SagaSpec("r", (step,))
        self.orch.create("wf", spec, {})
        snapshot = self.orch.resume("wf", include_token=True)
        self.assertEqual(snapshot["status"], SAGA_COMPLETED)
        self.assertEqual(snapshot["steps"][0]["attempt_count"], 3)
        self.assertEqual(len(self.sleeps), 2, "the backoff was not taken through the injected sleep")

    def test_a_non_idempotent_step_is_not_retried_even_when_retryable_says_yes(self):
        calls: List[Any] = []

        def execute(context: Dict[str, Any]) -> Dict[str, Any]:
            calls.append(("run", "a"))
            raise TimeoutError("transient")

        # A compensator, so the step is not a pivot: this test is about retries, and
        # a step that declares none of the three is refused before it runs.
        step = SagaStep(name="a", execute=execute, retryable=lambda exc: True,
                        compensate=lambda context, result: {"undone": "a"})
        spec = SagaSpec("r", (step,))
        self.orch.create("wf", spec, {})
        snapshot = self.orch.resume("wf", include_token=True)
        self.assertEqual(snapshot["status"], SAGA_COMPENSATED)
        self.assertEqual(len(calls), 1, "a non-idempotent step was run again")
        self.assertEqual(self.sleeps, [])


class TestTheRecoveryGaps(SagaFixture):
    """The two places a crashed or retried undo could claim a clean ending."""

    def leave_compensating(self, workflow_id: str, step_index: int, *,
                           age: float = 600.0) -> None:
        with self.store.lock:
            self.store._db.execute("BEGIN IMMEDIATE")
            self.store._db.execute(
                "UPDATE sagas SET status = 'COMPENSATING', version = version + 1"
                " WHERE workflow_id = ?", (workflow_id,))
            self.store._db.execute(
                "UPDATE saga_steps SET status = 'COMPENSATING', updated_at = ?"
                " WHERE workflow_id = ? AND step_index = ?",
                (self.now - age, workflow_id, step_index))
            self.store._db.execute("COMMIT")

    def test_a_compensation_interrupted_by_a_crash_is_never_reported_as_done(self):
        calls: List[Any] = []
        spec = SagaSpec("two", (self.step("a", calls=calls),
                                self.step("b", calls=calls, fail=True)))
        self.orch.create("wf", spec, {})
        # Both steps ran; the undo of "a" was in flight when the process died.
        self.orch.resume("wf", include_token=True)
        with self.store.lock:
            self.store._db.execute("BEGIN IMMEDIATE")
            self.store._db.execute("UPDATE saga_steps SET status = 'SUCCEEDED'"
                                   " WHERE workflow_id = 'wf' AND step_index = 1")
            self.store._db.execute("COMMIT")
        self.leave_compensating("wf", 0)
        fresh = self.open_orch(self.open_store("saga.db"))
        snapshot = fresh.resume("wf", spec, include_token=True)
        self.assertEqual(snapshot["status"], SAGA_COMPENSATION_FAILED,
                         "a crashed undo was reported as a clean compensation")
        self.assertEqual(snapshot["steps"][0]["status"], STEP_COMPENSATION_FAILED)
        self.assertIn("interrupted", snapshot["steps"][0]["error"])
        events = [entry["event"] for entry in self.audit_entries()]
        self.assertIn("compensation_recovery", events)

    def test_a_retried_compensator_that_fails_again_ends_the_drain(self):
        attempts = {"n": 0}

        def execute(context: Dict[str, Any]) -> Dict[str, Any]:
            return {"did": "a"}

        def undo(context: Dict[str, Any], result: Dict[str, Any]) -> Dict[str, Any]:
            attempts["n"] += 1
            raise RuntimeError("the undo never works")

        spec = SagaSpec("retry", (SagaStep(name="a", execute=execute, compensate=undo),
                                  self.step("b", fail=True)))
        self.orch.create("wf", spec, {})
        first = self.orch.resume("wf", include_token=True)
        self.assertEqual(first["status"], SAGA_COMPENSATION_FAILED)
        second = self.orch.retry_compensation("wf")
        self.assertEqual(attempts["n"], 2, "the retried compensator did not run exactly once more")
        self.assertEqual(second["status"], SAGA_COMPENSATION_FAILED,
                         "a retry that failed again did not end in a terminal state")


class TestTheGateBoundary(SagaFixture):
    def test_a_gate_on_another_file_is_refused(self):
        gate = DurableApprovalGate(self.root / "other.db", clock=self.clock)
        self.addCleanup(gate.close)
        with self.assertRaises(SagaValidationError) as caught:
            SagaStore(self.root / "saga.db", clock=self.clock, gate=gate)
        self.assertIn("another file", str(caught.exception))

    def test_a_refused_store_leaves_no_audit_connection_open(self):
        """Refused construction must not open the file it refused.

        The store opens an audit log on its own path, and the gate check can refuse
        the store after that. Either the check comes first and nothing is opened, or
        what was opened is closed before the error leaves the constructor: a
        connection left behind is a handle on a file nobody will ever close.
        """
        import core.saga as saga_module

        opened: List[Any] = []
        real = saga_module.AuditLog

        class Recording(real):  # type: ignore[misc, valid-type]
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                super().__init__(*args, **kwargs)
                opened.append(self)

        saga_module.AuditLog = Recording
        self.addCleanup(setattr, saga_module, "AuditLog", real)

        gate = DurableApprovalGate(self.root / "saga.db", clock=lambda: 5.0)
        self.addCleanup(gate.close)
        with self.assertRaises(SagaValidationError) as caught:
            SagaStore(self.root / "saga.db", clock=self.clock, gate=gate)
        self.assertIn("clock", str(caught.exception))

        still_open = []
        for audit in opened:
            try:
                audit._db.execute("select 1")
            except sqlite3.ProgrammingError:
                continue
            still_open.append(audit)
        self.assertEqual(still_open, [],
                         "a refused store left its audit connection open")

    def test_a_gate_on_another_clock_is_refused(self):
        gate = DurableApprovalGate(self.root / "saga.db", clock=lambda: 5.0)
        self.addCleanup(gate.close)
        with self.assertRaises(SagaValidationError) as caught:
            SagaStore(self.root / "saga.db", clock=self.clock, gate=gate)
        self.assertIn("clock", str(caught.exception))


class TestTheHeartbeat(SagaFixture):
    """A running step says it is alive, so abandonment is evidence."""

    def stamp(self) -> float:
        """The row's stamp as another process would read it: a fresh connection."""
        connection = sqlite3.connect(str(self.store.path))
        try:
            return float(connection.execute(
                "SELECT updated_at FROM saga_steps WHERE workflow_id = 'wf'"
                " AND step_index = 0").fetchone()[0])
        finally:
            connection.close()

    def test_a_running_step_keeps_its_own_stamp_fresh(self):
        import threading
        import time

        started = threading.Event()
        release = threading.Event()

        def execute(context: Dict[str, Any]) -> Dict[str, Any]:
            started.set()
            release.wait(10)
            return {"done": True}

        spec = SagaSpec("slow", (SagaStep(name="slow", execute=execute, idempotent=True),))
        orch = SagaOrchestrator(self.store, clock=self.clock, sleep=self.sleeps.append,
                                recovery_after_s=1.5)
        orch.create("wf", spec, {})
        runner = threading.Thread(target=lambda: orch.resume("wf"), daemon=True)
        runner.start()
        try:
            self.assertTrue(started.wait(10), "the step never started")
            before = self.stamp()
            # The clock moves on while the step is still inside its work, and the
            # heartbeat is what keeps the row's stamp with it.
            self.now += 5.0
            time.sleep(2.2)
            self.assertGreater(self.stamp(), before, "the running step's stamp never moved")
            # A second runner on the same file sees a live step, not an abandoned
            # one: this is the case the heartbeat exists for.
            second = SagaOrchestrator(self.open_store("saga.db"), clock=self.clock,
                                      sleep=self.sleeps.append, recovery_after_s=1.5)
            # A conflict is not raised out of resume: it reports where the saga is,
            # which is still running, and leaves the step alone.
            other = second.resume("wf", spec, include_token=True)
            self.assertEqual(other["status"], "RUNNING")
            self.assertEqual(other["steps"][0]["status"], "RUNNING",
                             "a live step was halted because its lease looked old")
        finally:
            release.set()
            runner.join(10)


class TestApprovalScoping(SagaFixture):
    """One approval, one saga: the digest alone is not enough."""

    def paying(self, name: str, calls: List[Any]) -> SagaStep:
        def execute(context: Dict[str, Any]) -> Dict[str, Any]:
            calls.append(("run", name))
            return {"paid": name}

        return SagaStep(name="pay", execute=execute, requires_approval=True,
                        approval_ttl_s=60, compensate=lambda ctx, res: {},
                        binding_for=lambda ctx: ActionBinding("pay", "acme", "/invoices/7"))

    def test_a_newer_pending_approval_does_not_hide_a_granted_one(self):
        binding = ActionBinding("pay", "acme", "/invoices/7")
        older = self.store.gate.issue(binding)
        self.assertTrue(self.store.gate.grant(older.token))
        self.store.gate.issue(binding)   # newer, still pending
        self.assertEqual(self.store.gate.describe(binding), "granted")
        self.assertEqual(self.store.gate.live_token(binding), older.token)

    def test_two_sagas_with_one_action_do_not_spend_each_others_approval(self):
        first: List[Any] = []
        second: List[Any] = []
        spec_a = SagaSpec("a", (self.paying("a", first),))
        spec_b = SagaSpec("b", (self.paying("b", second),))
        self.orch.create("wf-a", spec_a, {})
        self.orch.create("wf-b", spec_b, {})
        paused_a = self.orch.resume("wf-a", include_token=True)
        paused_b = self.orch.resume("wf-b", include_token=True)
        self.assertEqual(paused_a["status"], SAGA_AWAITING_APPROVAL)
        self.assertEqual(paused_b["status"], SAGA_AWAITING_APPROVAL)
        # Only A's approval is granted. B is resumed first, while A's approval is
        # still live: a digest-only match would let B spend it and run.
        self.assertTrue(self.store.gate.grant(paused_a["approval_token"]))
        still_b = self.orch.resume("wf-b", include_token=True)
        self.assertEqual(still_b["status"], SAGA_AWAITING_APPROVAL,
                         "one saga spent another saga's approval")
        self.assertEqual(second, [], "the wrong saga ran its step")
        done_a = self.orch.resume("wf-a", include_token=True)
        self.assertEqual(done_a["status"], SAGA_COMPLETED)
        self.assertEqual(first, [("run", "a")])

    def test_an_approval_survives_a_restart(self):
        calls: List[Any] = []
        spec = SagaSpec("pay", (self.paying("pay", calls),))
        self.orch.create("wf", spec, {})
        paused = self.orch.resume("wf", include_token=True)
        fresh_store = self.open_store("saga.db")
        fresh = self.open_orch(fresh_store)
        self.assertTrue(fresh_store.gate.grant(paused["approval_token"]))
        done = fresh.resume("wf", spec, include_token=True)
        self.assertEqual(done["status"], SAGA_COMPLETED)
        self.assertEqual(calls, [("run", "pay")])


class TestShutdown(SagaFixture):
    def test_a_keyboard_interrupt_is_not_a_step_failure(self):
        def execute(context: Dict[str, Any]) -> Dict[str, Any]:
            raise KeyboardInterrupt()

        spec = SagaSpec("one", (SagaStep(name="a", execute=execute,
                                         compensate=lambda ctx, res: {}),))
        self.orch.create("wf", spec, {})
        with self.assertRaises(KeyboardInterrupt):
            self.orch.resume("wf", include_token=True)
        after = self.orch.get("wf")
        self.assertEqual(after.status, "RUNNING")
        self.assertEqual(after.steps[0].status, "RUNNING",
                         "a shutdown was recorded as a step failure")
        self.assertEqual(after.steps[0].error_text, "")


class TestPartACleanups(SagaFixture):
    def test_resolve_manual_on_a_pivot_records_the_pivot(self):
        calls: List[Any] = []
        spec = SagaSpec("pivot", (self.step("ship", calls=calls, compensate=False),
                                  self.step("after", calls=calls)))
        self.orch.create("wf", spec, {})
        with self.store.lock:
            self.store._db.execute("BEGIN IMMEDIATE")
            self.store._db.execute(
                "UPDATE sagas SET status = 'NEEDS_MANUAL_REVIEW', current_step_index = 0,"
                " version = version + 1 WHERE workflow_id = 'wf'")
            self.store._db.execute(
                "UPDATE saga_steps SET status = 'NEEDS_MANUAL_REVIEW'"
                " WHERE workflow_id = 'wf' AND step_index = 0")
            self.store._db.execute("COMMIT")
        snapshot = self.orch.resolve_manual("wf", 0, "succeeded", "the message went out", spec)
        self.assertTrue(snapshot["pivot_passed"],
                        "a resolved pivot step did not record that the pivot was passed")
        self.assertEqual(snapshot["status"], SAGA_COMPLETED)

    def test_a_keyboard_interrupt_in_a_compensator_leaves_it_compensating(self):
        def execute(context: Dict[str, Any]) -> Dict[str, Any]:
            return {"did": "a"}

        def undo(context: Dict[str, Any], result: Dict[str, Any]) -> Dict[str, Any]:
            raise KeyboardInterrupt()

        spec = SagaSpec("two", (SagaStep(name="a", execute=execute, compensate=undo),
                                self.step("b", fail=True)))
        self.orch.create("wf", spec, {})
        with self.assertRaises(KeyboardInterrupt):
            self.orch.resume("wf", include_token=True)
        after = self.orch.get("wf")
        self.assertEqual(after.steps[0].status, "COMPENSATING",
                         "a shutdown was recorded as a failed compensator")
        self.assertEqual(after.steps[0].error_text, "")
