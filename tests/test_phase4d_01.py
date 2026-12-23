"""Phase 4D-1 tests: the unified runtime, the audit anchor and the spec registry.

Every test here is offline: one temporary state directory, one fake clock, no
network and no vault on disk. The failures that matter are the ones where a
number or a record would claim something the store does not hold, so each
refusal is driven from the store's own bytes rather than from a flag.
"""

from __future__ import annotations

import json
import sqlite3
import tempfile
import sys
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.approval import ActionBinding, AuditLog, DurableApprovalGate
from core.master_agent import (
    ANCHOR_FILENAME,
    AuditAnchor,
    AuditAnchorStore,
    CredentialInContext,
    MasterAgent,
    RuntimeIntegrityError,
    SpecRegistry,
    build_runtime,
)
from core.saga import (SAGA_COMPLETED, SagaError, SagaOrchestrator, SagaSpec,
                       SagaStep, SagaValidationError)
from core.secrets import SecretRedactor


class Clock:
    """A clock the test moves by hand, shared by every store in a runtime."""

    def __init__(self, start: float = 1_000.0) -> None:
        self.now = float(start)

    def __call__(self) -> float:
        return self.now

    def tick(self, seconds: float = 1.0) -> None:
        self.now += float(seconds)


def plain_step(name: str = "work", *, calls: Optional[List[str]] = None) -> SagaStep:
    def execute(context: Dict[str, Any]) -> Dict[str, Any]:
        if calls is not None:
            calls.append(name)
        return {"did": name}

    def undo(context: Dict[str, Any], result: Dict[str, Any]) -> Dict[str, Any]:
        return {"undid": name}

    return SagaStep(name=name, execute=execute, compensate=undo, idempotent=True)


def approval_step(name: str = "send") -> SagaStep:
    def execute(context: Dict[str, Any]) -> Dict[str, Any]:
        return {"sent": True}

    return SagaStep(
        name=name,
        execute=execute,
        requires_approval=True,
        # A send is a write that cannot be undone or repeated, so a raise from it
        # goes to a person. The engine refuses a step that declares none of the
        # three, and this fixture is a step, not an exception to the rule.
        halts_on_raise=True,
        binding_for=lambda context: ActionBinding(operation="send", target="owner"),
    )


class TestACancelledSagaSaysWhatItDid(unittest.TestCase):
    """Cancellation leaves the steps that ran alone, the rest unrun, and says both.

    The three outcomes that look alike from outside - finished, cancelled, and
    stopped with a step possibly executed - have to be distinguishable in the
    receipt, because the question a person asks after a stop is "did the send
    happen", and a status word alone cannot answer it.
    """

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.clock = Clock()
        self.runtime = build_runtime(self.dir / "state", clock=self.clock)
        self.addCleanup(self.runtime.store.close)
        self.orchestrator = SagaOrchestrator(self.runtime.store, clock=self.clock)

    def _spec(self, calls, *, second_requires_approval=False):
        first = plain_step("first", calls=calls)
        second = (approval_step("second") if second_requires_approval
                  else plain_step("second", calls=calls))
        third = plain_step("third", calls=calls)
        return SagaSpec(name="three steps", steps=[first, second, third])

    def test_cancelling_before_a_step_runs_leaves_the_later_steps_unrun(self):
        calls: List[str] = []
        spec = SagaSpec(name="two steps", steps=[plain_step("first", calls=calls),
                                                 plain_step("second", calls=calls)])
        # A saga that has not been resumed yet: nothing has run.
        self.orchestrator.create("wf-cancel-1", spec, {})
        snapshot = self.orchestrator.cancel("wf-cancel-1", reason="the owner changed his mind")
        self.assertEqual(snapshot["status"], "CANCELLED")
        self.assertEqual(calls, [], "a step ran after the saga was cancelled")
        self.assertEqual(snapshot["partial"]["stopped"], "cancelled")
        self.assertEqual(snapshot["partial"]["ran"], [])
        self.assertEqual(snapshot["partial"]["not_run"], [0, 1])
        self.assertIn("changed his mind", snapshot["partial"]["reason"])
        self.assertTrue(snapshot["cancelled"]["cancelled"])
        # And it stays cancelled: resuming does not restart it.
        again = self.orchestrator.resume("wf-cancel-1", spec)
        self.assertEqual(again["status"], "CANCELLED")
        self.assertEqual(calls, [])

    def test_a_cancelled_saga_keeps_the_steps_that_ran_and_names_the_ones_that_did_not(self):
        calls: List[str] = []
        spec = self._spec(calls, second_requires_approval=True)
        self.orchestrator.create("wf-cancel-2", spec, {})
        # The first step runs, the second waits for an approval, and the owner cancels
        # while it waits - the case where the receipt has to say "one of three ran".
        paused = self.orchestrator.resume("wf-cancel-2", spec)
        self.assertEqual(paused["status"], "AWAITING_APPROVAL", paused)
        self.assertEqual(calls, ["first"])
        snapshot = self.orchestrator.cancel("wf-cancel-2", reason="too late to send")
        self.assertEqual(snapshot["status"], "CANCELLED")
        self.assertEqual(snapshot["partial"]["ran"], [0])
        self.assertEqual(snapshot["partial"]["not_run"], [1, 2])
        self.assertEqual(calls, ["first"], "cancelling ran something")
        # The steps that did not run are still PENDING, not rewritten as skipped: the
        # store says what happened, and the receipt says what it means.
        statuses = [step["status"] for step in snapshot["steps"]]
        # The waiting step is still AWAITING_APPROVAL: cancelling does not pretend the
        # approval was refused, and `partial` counts it as not run either way.
        self.assertEqual(statuses, ["SUCCEEDED", "AWAITING_APPROVAL", "PENDING"])

    def test_cancelling_while_a_step_is_running_is_recorded_as_uncertain(self):
        calls: List[str] = []

        def slow(context: Dict[str, Any]) -> Dict[str, Any]:
            calls.append("slow")
            raise RuntimeError("the store is locked")

        spec = SagaSpec(name="one step", steps=[SagaStep(
            name="slow", execute=slow, idempotent=False, halts_on_raise=True)])
        self.orchestrator.create("wf-cancel-3", spec, {})
        # Leave the step in RUNNING the way a killed process would: the write-ahead row
        # is there and nothing else is.
        with self.runtime.store.lock:
            self.runtime.store._db.execute(
                "UPDATE saga_steps SET status = 'RUNNING' WHERE workflow_id = ?",
                ("wf-cancel-3",))
            self.runtime.store._db.execute(
                "UPDATE sagas SET status = 'RUNNING' WHERE workflow_id = ?",
                ("wf-cancel-3",))
            self.runtime.store._db.commit()
        snapshot = self.orchestrator.cancel("wf-cancel-3", reason="shutting down")
        self.assertEqual(snapshot["status"], "NEEDS_MANUAL_REVIEW")
        self.assertTrue(snapshot["partial"]["execution_uncertain"])
        self.assertEqual(snapshot["partial"]["unknown"], [0])
        self.assertEqual(snapshot["partial"]["stopped"], "uncertain")
        self.assertIn("whether it executed cannot be told", snapshot["partial"]["reason"])

    def test_cancelling_a_finished_saga_changes_nothing(self):
        calls: List[str] = []
        spec = SagaSpec(name="one step", steps=[plain_step("first", calls=calls)])
        self.orchestrator.create("wf-cancel-4", spec, {})
        finished = self.orchestrator.resume("wf-cancel-4", spec)
        self.assertEqual(finished["status"], "COMPLETED")
        snapshot = self.orchestrator.cancel("wf-cancel-4")
        self.assertEqual(snapshot["status"], "COMPLETED")
        self.assertFalse(snapshot["cancelled"]["cancelled"])
        self.assertIn("already finished", snapshot["cancelled"]["reason"])
        self.assertEqual(snapshot["partial"]["stopped"], "completed")


class TestCancellationThroughTheDispatcher(unittest.TestCase):
    """The dispatcher's own door, not the orchestrator's: the runtime still runs."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.clock = Clock()
        self.calls: List[str] = []
        spec = SagaSpec(name="two", steps=[plain_step("first", calls=self.calls),
                                           plain_step("second", calls=self.calls)])
        self.agent = MasterAgent.open(self.dir / "state", specs={"two": spec},
                                      clock=self.clock)
        self.addCleanup(self.agent.close)

    def test_cancelling_through_the_dispatcher_stops_the_work_and_keeps_the_receipt(self):
        self.agent.submit("two", "wf-dispatch-1", {})
        view = self.agent.cancel("wf-dispatch-1", reason="the owner stopped it")
        self.assertEqual(view["status"], "CANCELLED", view)
        self.assertEqual(view["partial"]["stopped"], "cancelled")
        self.assertEqual(view["partial"]["not_run"], [0, 1])
        self.assertEqual(self.calls, [], "a step ran after the dispatcher cancelled")
        # The dispatcher's view never carries the raw approval token.
        self.assertNotIn("approval_token", view)
        # And the run does not restart it.
        again = self.agent.run_or_resume("wf-dispatch-1")
        self.assertEqual(again["status"], "CANCELLED", again)
        self.assertEqual(self.calls, [])


class FakeChannel:
    def __init__(self) -> None:
        self.delivered: List[Dict[str, Any]] = []

    def deliver_request(self, **kwargs: Any) -> None:
        self.delivered.append(kwargs)


class FakeAudit:
    """Just enough of an AuditLog for the anchor's own refusals."""

    def __init__(self, entries: List[Dict[str, Any]]) -> None:
        self._entries = entries

    def entries(self, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        return list(self._entries)

    def head_anchor(self):
        if not self._entries:
            return (0, "genesis")
        last = self._entries[-1]
        return (int(last["seq"]), str(last["entry_hash"]))


class AnchorCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def store(self, name: str = ANCHOR_FILENAME) -> AuditAnchorStore:
        return AuditAnchorStore(self.dir / name)


class TestTheAnchorRefusals(AnchorCase):
    def test_a_pin_ahead_of_the_head_is_refused(self):
        store = self.store()
        store.advance((5, "hash5"))
        audit = FakeAudit([{"seq": 1, "entry_hash": "hash1"}, {"seq": 2, "entry_hash": "hash2"}])
        with self.assertRaises(RuntimeIntegrityError) as caught:
            store.check(audit)
        # The reason matters: without it, the same test passes on the refusal
        # meant for a missing entry and never proves the tail-deletion check.
        self.assertIn("entries were removed", str(caught.exception))

    def test_a_missing_entry_at_the_pinned_sequence_is_refused(self):
        store = self.store()
        store.advance((2, "hash2"))
        audit = FakeAudit([{"seq": 1, "entry_hash": "hash1"}, {"seq": 3, "entry_hash": "hash3"}])
        with self.assertRaises(RuntimeIntegrityError) as caught:
            store.check(audit)
        self.assertIn("truncated and renumbered", str(caught.exception))

    def test_a_different_hash_at_the_pinned_sequence_is_refused(self):
        store = self.store()
        store.advance((2, "hash2"))
        audit = FakeAudit([{"seq": 1, "entry_hash": "hash1"}, {"seq": 2, "entry_hash": "other"}])
        with self.assertRaises(RuntimeIntegrityError) as caught:
            store.check(audit)
        self.assertIn("rewritten", str(caught.exception))

    def test_the_pin_never_moves_backwards(self):
        store = self.store()
        store.advance((7, "hash7"))
        with self.assertRaises(RuntimeIntegrityError):
            store.advance((6, "hash6"))
        self.assertEqual(store.read(), AuditAnchor(seq=7, entry_hash="hash7"))

    def test_the_same_sequence_with_another_hash_is_refused(self):
        store = self.store()
        store.advance((7, "hash7"))
        with self.assertRaises(RuntimeIntegrityError):
            store.advance((7, "rewritten"))
        self.assertEqual(store.read(), AuditAnchor(seq=7, entry_hash="hash7"))

    def test_a_pin_that_is_not_a_pair_is_refused(self):
        (self.dir / ANCHOR_FILENAME).write_text(json.dumps({"seq": 3}), encoding="utf-8")
        with self.assertRaises(RuntimeIntegrityError):
            self.store().read()

    def test_an_anchor_that_was_never_written_is_not_an_error(self):
        self.assertIsNone(self.store().read())


class TestTheUnifiedRuntime(AnchorCase):
    def test_a_separate_file_audit_log_is_refused(self):
        audit = AuditLog(self.dir / "elsewhere.db")
        self.addCleanup(audit.close)
        with self.assertRaises(SagaValidationError):
            build_runtime(self.dir / "state", audit=audit)

    def test_a_separate_file_gate_is_refused(self):
        gate = DurableApprovalGate(self.dir / "elsewhere.db")
        self.addCleanup(gate.close)
        with self.assertRaises(SagaValidationError):
            build_runtime(self.dir / "state", gate=gate)

    def test_a_gate_on_another_clock_is_refused(self):
        clock = Clock()
        other = Clock()
        gate = DurableApprovalGate(self.dir / "state" / "saga.db", clock=other)
        self.addCleanup(gate.close)
        with self.assertRaises(SagaValidationError):
            build_runtime(self.dir / "state", clock=clock, gate=gate)

    def test_the_three_stores_share_one_resolved_file(self):
        runtime = build_runtime(self.dir / "state", clock=Clock())
        self.addCleanup(runtime.close)
        self.assertEqual(runtime.store.path.resolve(), runtime.path)
        self.assertEqual(runtime.audit.path.resolve(), runtime.path)
        self.assertEqual(runtime.gate.path.resolve(), runtime.path)

    def test_a_deleted_tail_is_refused_by_the_agent(self):
        clock = Clock()
        agent = MasterAgent.open(self.dir / "state", specs={"w": SagaSpec("w", (plain_step(),))},
                                 clock=clock)
        agent.submit("w", "wf", {})
        agent.close()
        connection = sqlite3.connect(str(self.dir / "state" / "saga.db"))
        connection.execute("DELETE FROM audit_log WHERE seq = (SELECT MAX(seq) FROM audit_log)")
        connection.commit()
        connection.close()
        with self.assertRaises(RuntimeIntegrityError):
            MasterAgent.open(self.dir / "state", specs={"w": SagaSpec("w", (plain_step(),))},
                             clock=clock)

    def test_the_pin_advances_with_every_state_changing_call(self):
        clock = Clock()
        agent = MasterAgent.open(self.dir / "state", specs={"w": SagaSpec("w", (plain_step(),))},
                                 clock=clock)
        self.addCleanup(agent.close)
        before = agent.runtime.anchor.read()
        agent.submit("w", "wf", {})
        after_submit = agent.runtime.anchor.read()
        agent.run_or_resume("wf")
        after_run = agent.runtime.anchor.read()
        self.assertIsNotNone(after_submit)
        self.assertGreater(after_submit.seq, before.seq if before else 0)
        self.assertGreater(after_run.seq, after_submit.seq)


class TestTheSpecRegistry(unittest.TestCase):
    def test_a_registry_is_read_only(self):
        registry = SpecRegistry({"w": SagaSpec("w", (plain_step(),))})
        with self.assertRaises(TypeError):
            registry._specs["x"] = SagaSpec("x", (plain_step(),))  # type: ignore[index]
        self.assertFalse(hasattr(registry, "add"))
        self.assertEqual(registry.names(), ("w",))

    def test_a_key_that_disagrees_with_the_spec_name_is_refused(self):
        with self.assertRaises(SagaValidationError):
            SpecRegistry({"w": SagaSpec("other", (plain_step(),))})

    def test_an_unknown_name_is_refused_with_the_known_names(self):
        registry = SpecRegistry({"w": SagaSpec("w", (plain_step(),))})
        with self.assertRaises(SagaValidationError) as caught:
            registry.get("nope")
        self.assertIn("w", str(caught.exception))

    def test_an_empty_registry_is_refused(self):
        with self.assertRaises(SagaValidationError):
            SpecRegistry({})


class TestTheAgentFacade(AnchorCase):
    def agent(self, *, specs: Optional[Dict[str, SagaSpec]] = None,
              channel: Optional[FakeChannel] = None, clock: Optional[Clock] = None) -> MasterAgent:
        specs = specs if specs is not None else {"w": SagaSpec("w", (plain_step(),))}
        agent = MasterAgent.open(self.dir / "state", specs=specs,
                                 clock=clock if clock is not None else Clock(),
                                 approval_channel=channel)
        self.addCleanup(agent.close)
        return agent

    def test_a_credential_shaped_key_in_the_context_is_refused(self):
        agent = self.agent()
        for key in ("token", "github_token", "API_KEY", "password", "authorization"):
            with self.assertRaises(CredentialInContext, msg=key):
                agent.submit("w", f"wf-{key}", {key: "value"})

    def test_an_unknown_workflow_name_is_refused_before_a_saga_exists(self):
        agent = self.agent()
        with self.assertRaises(SagaValidationError):
            agent.submit("nope", "wf", {})
        self.assertIsNone(agent.runtime.store.get("wf"))

    def test_a_workflow_whose_name_left_the_registry_is_refused(self):
        clock = Clock()
        first = self.agent(clock=clock)
        first.submit("w", "wf", {})
        first.close()
        narrow = MasterAgent.open(self.dir / "state",
                                  specs={"other": SagaSpec("other", (plain_step("other"),))},
                                  clock=clock)
        self.addCleanup(narrow.close)
        with self.assertRaises(SagaValidationError):
            narrow.run_or_resume("wf")

    def test_a_context_that_is_not_a_mapping_is_refused(self):
        agent = self.agent()
        with self.assertRaises(CredentialInContext):
            agent.submit("w", "wf", ["token"])  # type: ignore[arg-type]

    def test_a_restart_resumes_a_workflow_it_did_not_create(self):
        clock = Clock()
        first = self.agent(clock=clock)
        first.submit("w", "wf", {})
        first.close()
        second = self.agent(clock=clock)
        snapshot = second.run_or_resume("wf")
        self.assertEqual(snapshot["status"], SAGA_COMPLETED)
        self.assertEqual(snapshot["steps"][0]["result"], {"did": "work"})

    def test_the_token_is_delivered_once_and_never_returned(self):
        channel = FakeChannel()
        agent = self.agent(specs={"w": SagaSpec("w", (approval_step(),))}, channel=channel)
        agent.submit("w", "wf", {})
        paused = agent.run_or_resume("wf")
        self.assertEqual(paused["status"], "AWAITING_APPROVAL")
        self.assertNotIn("approval_token", paused)
        self.assertEqual(len(channel.delivered), 1)
        self.assertEqual(channel.delivered[0]["workflow_id"], "wf")
        self.assertTrue(channel.delivered[0]["raw_token"])
        again = agent.run_or_resume("wf")
        self.assertEqual(len(channel.delivered), 1, "the token was delivered twice")
        self.assertNotIn("approval_token", again)

    def test_a_second_approval_step_gets_its_own_delivery(self):
        channel = FakeChannel()
        second = SagaStep(
            name="send-two",
            execute=lambda context: {"sent": 2},
            requires_approval=True,
            halts_on_raise=True,
            binding_for=lambda context: ActionBinding(operation="send", target="second"),
        )
        agent = self.agent(specs={"w": SagaSpec("w", (approval_step(), second))}, channel=channel)
        agent.submit("w", "wf", {})
        first = agent.run_or_resume("wf", include_token=True)
        agent.approve_by_token(first["approval_token"])
        paused_again = agent.run_or_resume("wf")
        self.assertEqual(paused_again["status"], "AWAITING_APPROVAL")
        self.assertEqual(paused_again["current_step_index"], 1)
        self.assertEqual(len(channel.delivered), 2, "the second approval step was never delivered")
        self.assertEqual(channel.delivered[1]["step_name"], "send-two")
        self.assertNotEqual(channel.delivered[0]["raw_token"], channel.delivered[1]["raw_token"])

    def test_a_caller_that_asks_for_the_token_gets_it_once(self):
        agent = self.agent(specs={"w": SagaSpec("w", (approval_step(),))})
        agent.submit("w", "wf", {})
        snapshot = agent.run_or_resume("wf", include_token=True)
        self.assertTrue(snapshot["approval_token"])
        self.assertTrue(agent.approve_by_token(snapshot["approval_token"]))
        done = agent.run_or_resume("wf")
        self.assertEqual(done["status"], SAGA_COMPLETED)

    def test_status_reports_the_live_approval_and_no_token(self):
        agent = self.agent(specs={"w": SagaSpec("w", (approval_step(),))})
        agent.submit("w", "wf", {})
        agent.run_or_resume("wf", include_token=True)
        view = agent.status("wf")
        self.assertNotIn("approval_token", view)
        self.assertEqual(view["approval"]["state"], "pending")
        self.assertEqual(view["approval"]["operation"], "send")
        self.assertIn("token_ref", view["approval"])

    def test_a_denied_approval_compensates_and_says_so(self):
        agent = self.agent(specs={"w": SagaSpec("w", (plain_step(), approval_step()))})
        agent.submit("w", "wf", {})
        snapshot = agent.run_or_resume("wf", include_token=True)
        self.assertTrue(agent.deny_by_token(snapshot["approval_token"], "not today"))
        after = agent.run_or_resume("wf")
        # Spending and revoking share consumed_at in this schema, so the honest
        # word for the state is the one describe() uses. What must not happen is
        # a clean ending: the step that needed the approval did not run.
        self.assertEqual(after["status"], "COMPENSATED")
        self.assertEqual(after["steps"][0]["status"], "COMPENSATED")
        self.assertEqual(after["steps"][1]["status"], "FAILED")
        self.assertIn("spent_or_revoked", after["steps"][1]["error"])

    def test_verify_integrity_reports_the_head_and_the_pin(self):
        agent = self.agent()
        agent.submit("w", "wf", {})
        report = agent.verify_integrity()
        self.assertTrue(report["ok"])
        self.assertEqual(report["anchor"]["seq"], report["head"]["seq"])
        self.assertEqual(report["anchor"]["entry_hash"], report["head"]["entry_hash"])


class TestTheRedactorIsWired(AnchorCase):
    def test_a_vault_secret_is_registered_and_scrubbed(self):
        secret = "sk-live-abcdef1234567890"
        redactor = SecretRedactor({})
        agent = MasterAgent.open(self.dir / "state", specs={"w": SagaSpec("w", (plain_step(),))},
                                 clock=Clock(), redactor=redactor)
        self.addCleanup(agent.close)
        redactor.add(secret, "github_token")
        snapshot = agent.submit("w", "wf", {"note": f"the key is {secret}"})
        self.assertNotIn(secret, json.dumps(snapshot))
        self.assertIn("redacted", json.dumps(snapshot).lower())


class TestTheDeliveredRequestMatchesTheStoredOne(AnchorCase):
    def test_the_delivered_reference_is_the_stored_one(self):
        channel = FakeChannel()
        agent = MasterAgent.open(self.dir / "state",
                                 specs={"w": SagaSpec("w", (approval_step(),))},
                                 clock=Clock(), approval_channel=channel)
        self.addCleanup(agent.close)
        agent.submit("w", "wf", {})
        agent.run_or_resume("wf", include_token=True)
        status = agent.status("wf")
        self.assertEqual(channel.delivered[0]["token_ref"], status["approval"]["token_ref"])
        self.assertNotEqual(channel.delivered[0]["token_ref"], "send",
                            "the reference is the step name, not what the gate issued")

    def test_the_delivered_expiry_is_the_gate_rows_expiry(self):
        channel = FakeChannel()
        agent = MasterAgent.open(self.dir / "state",
                                 specs={"w": SagaSpec("w", (approval_step(),))},
                                 clock=Clock(), approval_channel=channel)
        self.addCleanup(agent.close)
        agent.submit("w", "wf", {})
        snapshot = agent.run_or_resume("wf", include_token=True)
        row = agent.runtime.gate.get(snapshot["approval_token"])
        self.assertIsNotNone(row)
        self.assertIsNotNone(channel.delivered[0]["expires_at"])
        self.assertEqual(channel.delivered[0]["expires_at"], row.expires_at)

    def test_a_reference_that_disagrees_with_the_token_is_refused(self):
        class Row:
            approval_token_ref = "someone-elses-reference"
        from core.approval import token_reference as reference
        with self.assertRaises(SagaError) as caught:
            MasterAgent._checked_token_ref(Row(), "the-real-token")
        self.assertIn("does not match", str(caught.exception))
        self.assertEqual(MasterAgent._checked_token_ref(None, "the-real-token"),
                         reference("the-real-token"))

    def test_the_delivered_binding_is_the_action_the_saga_will_compare(self):
        channel = FakeChannel()
        agent = MasterAgent.open(self.dir / "state",
                                 specs={"w": SagaSpec("w", (approval_step(),))},
                                 clock=Clock(), approval_channel=channel)
        self.addCleanup(agent.close)
        agent.submit("w", "wf", {})
        agent.run_or_resume("wf", include_token=True)
        row = agent.runtime.store.get("wf")
        stored = row.step(0).input_digest
        self.assertEqual(channel.delivered[0]["binding"].digest(), stored,
                         "the person was asked about a different action than the saga checks")

    def test_a_step_with_no_binding_is_never_delivered_as_unknown(self):
        with self.assertRaises(SagaError) as caught:
            MasterAgent._binding_for(None, {}, 0)
        self.assertIn("cannot be named", str(caught.exception))
        # SagaStep.validate() refuses this at construction, so the guard is only
        # reachable through a step that lost its binding afterwards. That is
        # exactly the shape a guard is for, and it is tested rather than assumed.
        nameless = SagaStep(name="nameless", execute=lambda context: {},
                            requires_approval=True, halts_on_raise=True,
                            binding_for=lambda context: ActionBinding(operation="send"))
        object.__setattr__(nameless, "binding_for", None)
        with self.assertRaises(SagaError):
            MasterAgent._binding_for(nameless, {}, 0)

    def test_a_binding_that_is_not_an_action_binding_is_refused(self):
        wrong = SagaStep(name="wrong", execute=lambda context: {},
                         requires_approval=True, halts_on_raise=True,
                         binding_for=lambda context: "send")
        with self.assertRaises(SagaError):
            MasterAgent._binding_for(wrong, {}, 0)

    def test_the_binding_sees_the_context_the_saga_stored(self):
        seen: List[Dict[str, Any]] = []

        def binding_for(context: Dict[str, Any]) -> ActionBinding:
            seen.append(dict(context))
            return ActionBinding(operation="send", target=str(context.get("who")))

        step = SagaStep(name="send", execute=lambda context: {"sent": True},
                        requires_approval=True, binding_for=binding_for,
                        halts_on_raise=True)
        agent = MasterAgent.open(self.dir / "state", specs={"w": SagaSpec("w", (step,))},
                                 clock=Clock(), approval_channel=FakeChannel())
        self.addCleanup(agent.close)
        agent.submit("w", "wf", {"who": "owner", "note": "hello"})
        agent.run_or_resume("wf", include_token=True)
        self.assertEqual(seen[0], agent.runtime.store.get("wf").context())


class TestTheVaultIsWiredToTheRedactor(AnchorCase):
    def vault(self, redactor, *, key: str = "vault-key-123456"):
        from core.vault import EncryptedCredentialVault
        vault = EncryptedCredentialVault(self.dir / "vault.json", master_key=key,
                                        redactor=redactor)
        vault.put("github_token", "ghp-abcdefghijklmnopqrstuvwxyz0123456789")
        return vault

    def test_a_secret_in_the_vault_is_scrubbed_from_the_saga(self):
        redactor = SecretRedactor({})
        vault = self.vault(redactor)
        secret = "ghp-abcdefghijklmnopqrstuvwxyz0123456789"
        agent = MasterAgent.open(self.dir / "state", specs={"w": SagaSpec("w", (plain_step(),))},
                                 clock=Clock(), redactor=redactor, vault=vault)
        self.addCleanup(agent.close)
        snapshot = agent.submit("w", "wf", {"note": f"key {secret}"})
        self.assertNotIn(secret, json.dumps(snapshot))
        stored = agent.runtime.store.get("wf").context()
        self.assertNotIn(secret, json.dumps(stored), "the secret reached the saga's own tables")

    def test_a_vault_built_with_another_redactor_is_refused(self):
        redactor = SecretRedactor({})
        vault = self.vault(SecretRedactor({}))
        with self.assertRaises(SagaValidationError):
            MasterAgent.open(self.dir / "state", specs={"w": SagaSpec("w", (plain_step(),))},
                             clock=Clock(), redactor=redactor, vault=vault)

    def test_something_that_is_not_a_vault_is_refused(self):
        class NotAVault:
            """The right redactor, no loader: only the loader guard can refuse this."""
            def __init__(self, redactor: SecretRedactor) -> None:
                self.redactor = redactor
        redactor = SecretRedactor({})
        with self.assertRaises(SagaValidationError):
            MasterAgent.open(self.dir / "state", specs={"w": SagaSpec("w", (plain_step(),))},
                             clock=Clock(), redactor=redactor, vault=NotAVault(redactor))


class TestTheSmallerBugs(AnchorCase):
    def agent(self, *, specs=None, channel=None):
        agent = MasterAgent.open(self.dir / "state",
                                 specs=specs or {"w": SagaSpec("w", (plain_step(),))},
                                 clock=Clock(), approval_channel=channel)
        self.addCleanup(agent.close)
        return agent

    def test_a_credential_key_nested_in_a_list_is_refused(self):
        agent = self.agent()
        with self.assertRaises(CredentialInContext) as caught:
            agent.submit("w", "wf", {"args": [{"api-key": "x"}]})
        self.assertIn("args[0].api-key", str(caught.exception))
        self.assertIsNone(agent.runtime.store.get("wf"))

    def test_a_credential_key_nested_in_a_mapping_is_refused(self):
        agent = self.agent()
        with self.assertRaises(CredentialInContext) as caught:
            agent.submit("w", "wf", {"payload": {"outer": {"access-token": "x"}}})
        self.assertIn("payload.outer.access-token", str(caught.exception))

    def test_a_hyphenated_credential_key_is_one_name(self):
        agent = self.agent()
        for key in ("api-key", "api_key", "API-KEY"):
            with self.assertRaises(CredentialInContext, msg=key):
                agent.submit("w", f"wf-{key}", {key: "x"})

    def test_status_redacts_the_approval_it_attaches(self):
        secret = "ghp-abcdefghijklmnopqrstuvwxyz0123456789"
        step = SagaStep(name="send", execute=lambda context: {"sent": True},
                        requires_approval=True, halts_on_raise=True,
                        binding_for=lambda context: ActionBinding(operation="send",
                                                                  target=secret))
        redactor = SecretRedactor({})
        redactor.add(secret, "github_token")
        agent = MasterAgent.open(self.dir / "state", specs={"w": SagaSpec("w", (step,))},
                                 clock=Clock(), redactor=redactor)
        self.addCleanup(agent.close)
        agent.submit("w", "wf", {})
        agent.run_or_resume("wf", include_token=True)
        view = agent.status("wf")
        self.assertNotIn(secret, json.dumps(view))
        self.assertIn("redacted", json.dumps(view).lower())

    def test_a_refused_open_closes_the_runtime(self):
        from unittest import mock
        import core.master_agent as module
        runtime = build_runtime(self.dir / "state", clock=Clock())
        closed: List[bool] = []
        real_close = runtime.close

        def close() -> None:
            closed.append(True)
            real_close()

        runtime.close = close  # type: ignore[assignment]
        with mock.patch.object(module, "build_runtime", return_value=runtime):
            with mock.patch.object(module.MasterAgent, "verify_integrity",
                                   side_effect=RuntimeIntegrityError("broken")):
                with self.assertRaises(RuntimeIntegrityError):
                    MasterAgent.open(self.dir / "state",
                                     specs={"w": SagaSpec("w", (plain_step(),))}, clock=Clock())
        self.assertEqual(closed, [True], "a refused open left its connections open")


class TestTheAnchorRejectsCorruptPins(AnchorCase):
    def test_a_float_sequence_is_refused(self):
        (self.dir / ANCHOR_FILENAME).write_text(
            json.dumps({"seq": 1.0, "entry_hash": "hash1"}), encoding="utf-8")
        with self.assertRaises(RuntimeIntegrityError):
            self.store().read()

    def test_a_string_sequence_is_refused(self):
        (self.dir / ANCHOR_FILENAME).write_text(
            json.dumps({"seq": "1", "entry_hash": "hash1"}), encoding="utf-8")
        with self.assertRaises(RuntimeIntegrityError):
            self.store().read()

    def test_a_non_string_hash_is_refused(self):
        (self.dir / ANCHOR_FILENAME).write_text(
            json.dumps({"seq": 1, "entry_hash": 5}), encoding="utf-8")
        with self.assertRaises(RuntimeIntegrityError):
            self.store().read()

    def test_a_boolean_sequence_is_refused(self):
        (self.dir / ANCHOR_FILENAME).write_text(
            json.dumps({"seq": True, "entry_hash": "hash1"}), encoding="utf-8")
        with self.assertRaises(RuntimeIntegrityError):
            self.store().read()

    def test_a_negative_sequence_is_refused(self):
        (self.dir / ANCHOR_FILENAME).write_text(
            json.dumps({"seq": -3, "entry_hash": "hash1"}), encoding="utf-8")
        with self.assertRaises(RuntimeIntegrityError):
            self.store().read()

    def test_an_empty_hash_is_refused(self):
        (self.dir / ANCHOR_FILENAME).write_text(
            json.dumps({"seq": 4, "entry_hash": "  "}), encoding="utf-8")
        with self.assertRaises(RuntimeIntegrityError):
            self.store().read()

    def test_a_pin_on_an_empty_log_must_match_the_head(self):
        store = self.store()
        store.advance((0, "genesis"))
        self.assertIsNotNone(store.check(FakeAudit([]), (0, "genesis")))
        with self.assertRaises(RuntimeIntegrityError):
            store.check(FakeAudit([]), (0, "other"))

    def test_a_genesis_pin_allows_the_first_entry_to_chain_from_it(self):
        store = self.store()
        store.advance((0, "genesis"))
        grew = FakeAudit([{"seq": 1, "entry_hash": "hash1", "prev_hash": "genesis"}])
        self.assertEqual(store.check(grew), AuditAnchor(seq=0, entry_hash="genesis"))

    def test_a_genesis_pin_refuses_a_first_entry_that_chains_from_elsewhere(self):
        store = self.store()
        store.advance((0, "genesis"))
        rewritten = FakeAudit([{"seq": 1, "entry_hash": "hash1", "prev_hash": "other"}])
        with self.assertRaises(RuntimeIntegrityError) as caught:
            store.check(rewritten)
        self.assertIn("the first entry was replaced", str(caught.exception))

    def test_a_genesis_pin_refuses_a_log_with_no_first_entry(self):
        store = self.store()
        store.advance((0, "genesis"))
        with self.assertRaises(RuntimeIntegrityError) as caught:
            store.check(FakeAudit([{"seq": 7, "entry_hash": "hash7", "prev_hash": "hash6"}]))
        self.assertIn("truncated and renumbered", str(caught.exception))

    def test_a_crash_between_the_first_audit_entry_and_the_pin_write_does_not_brick_the_runtime(self):
        """The sequence that did brick it: pin at genesis, entry 1 committed, no advance, reopen."""
        clock = Clock()
        agent = MasterAgent.open(self.dir / "state", specs={"w": SagaSpec("w", (plain_step(),))},
                                 clock=clock)
        # Pin the empty log, exactly as a no-op call does, then write entry 1 and
        # do not advance the pin: this is the crash window.
        genesis = agent.runtime.audit.head_anchor()
        self.assertEqual(genesis[0], 0)
        agent.runtime.anchor.advance(genesis)
        # Write entry 1 through the orchestrator, which is what a crash between
        # the SQLite commit and the pin write leaves behind: the log has grown and
        # the pin still describes the empty log.
        agent.orchestrator.create("wf", SagaSpec("w", (plain_step(),)), {})
        agent.close()
        self.assertEqual(agent.runtime.anchor.read(), AuditAnchor(seq=0, entry_hash=genesis[1]))
        reopened = MasterAgent.open(self.dir / "state", specs={"w": SagaSpec("w", (plain_step(),))},
                                    clock=clock)
        self.addCleanup(reopened.close)
        report = reopened.verify_integrity()
        # 4E item 5: opening closes the lag instead of leaving it. The pin was
        # behind the chain and verified against it, so it is moved to the head -
        # and the reconciliation says so rather than happening silently.
        self.assertGreater(report["head"]["seq"], 0)
        self.assertEqual(report["anchor"]["seq"], report["head"]["seq"])
        reconciliation = report["anchor_reconciliation"]
        self.assertTrue(reconciliation["reconciled"])
        self.assertEqual(reconciliation["from"]["seq"], 0)
        self.assertEqual(reconciliation["to"]["seq"], report["head"]["seq"])

    # flock is POSIX-only; on Windows the pin falls back to the in-process
    # lock, which this test is specifically not measuring.
    @unittest.skipIf(sys.platform == "win32",
                     "flock does not exist on Windows: the pin degrades to the in-process lock there")
    def test_advance_takes_a_file_lock_beside_the_pin(self):
        store = self.store()
        store.advance((1, "hash1"))
        self.assertTrue((self.dir / (ANCHOR_FILENAME + ".lock")).exists(),
                        "no lock file, so two processes could race the pin")

if __name__ == "__main__":  # pragma: no cover
    unittest.main()
