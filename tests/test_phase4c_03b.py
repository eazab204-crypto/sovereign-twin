"""4C-3b: a durable approval gate and a hash-chained audit log.

The four gates that shipped before this pass are in-memory: they answer, and the
answer is gone with the process. These tests are about the durable form - an
approval bound to one action, spendable once, surviving a restart, and a record
of every decision that can be checked afterwards.
"""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from core.approval import (
    ActionBinding,
    AllowAllGate,
    AllowlistGate,
    ApprovalDenied,
    ApprovalRequest,
    AuditLog,
    CallbackGate,
    DenyAllGate,
    DurableApprovalGate,
    GENESIS,
    default_gate,
)
from core.secrets import SecretRedactor


class GateFixture(unittest.TestCase):
    """A gate in a temporary directory, and a clock the test owns."""

    def setUp(self) -> None:
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.root = Path(self._dir.name)
        self.now = 1_000_000.0
        self.gate = self.open_gate()

    def clock(self) -> float:
        return self.now

    def open_gate(self, name: str = "approvals.db", **kwargs: object) -> DurableApprovalGate:
        gate = DurableApprovalGate(self.root / name, clock=self.clock, **kwargs)  # type: ignore[arg-type]
        self.addCleanup(gate.close)
        return gate

    def granted(self, gate: DurableApprovalGate, binding: ActionBinding, **kwargs: object):
        approval = gate.issue(binding, **kwargs)  # type: ignore[arg-type]
        self.assertTrue(gate.grant(approval.token))
        return approval


class TestTheFourGatesStillWork(unittest.TestCase):
    """The contract this pass extends, pinned so extending it cannot change it."""

    def test_deny_all_refuses_and_allow_all_allows(self):
        request = ApprovalRequest("OPENAI_API_KEY")
        self.assertFalse(DenyAllGate().request("OPENAI_API_KEY"))
        self.assertTrue(AllowAllGate().request("OPENAI_API_KEY"))
        self.assertFalse(default_gate().request("OPENAI_API_KEY"))

    def test_allowlist_matches_key_and_purpose(self):
        gate = AllowlistGate(["A", "B"], purposes=["read"])
        self.assertTrue(gate.request("A", purpose="read"))
        self.assertFalse(gate.request("A", purpose="write"))
        self.assertFalse(gate.request("C", purpose="read"))

    def test_callback_gate_denies_when_the_callback_raises(self):
        def broken(request: ApprovalRequest) -> bool:
            raise RuntimeError("no approver today")

        self.assertFalse(CallbackGate(broken).request("A"))
        self.assertTrue(CallbackGate(lambda request: True).request("A"))

    def test_require_raises_when_the_answer_is_no(self):
        with self.assertRaises(ApprovalDenied):
            DenyAllGate().require("A")


class TestAnApprovalIsBoundToItsAction(GateFixture):
    def test_an_approval_cannot_be_spent_on_another_action(self):
        granted = ActionBinding(operation="pay", target="acme", path="/invoices/7")
        self.granted(self.gate, granted)
        # Every field is part of the digest: changing any one of them is a
        # different action and the approval does not cover it.
        for other in (ActionBinding("pay", "acme", "/invoices/8"),
                      ActionBinding("pay", "other", "/invoices/7"),
                      ActionBinding("delete", "acme", "/invoices/7")):
            with self.subTest(other=other.as_dict()):
                self.assertFalse(self.gate.consume(other))
        self.assertTrue(self.gate.consume(granted))

    def test_the_digest_is_over_the_action_and_nothing_else(self):
        first = ActionBinding("pay", "acme", "/invoices/7").digest()
        second = ActionBinding("pay", "acme", "/invoices/7").digest()
        self.assertEqual(first, second)
        self.assertEqual(len(first), 64)
        self.assertNotEqual(first, ActionBinding("pay", "acme", "/invoices/7 ").digest())


class TestAnApprovalIsSpentOnce(GateFixture):
    def test_a_second_consume_is_refused(self):
        binding = ActionBinding("pay", "acme", "/invoices/7")
        self.granted(self.gate, binding)
        self.assertTrue(self.gate.consume(binding))
        self.assertFalse(self.gate.consume(binding))

    def test_two_callers_cannot_spend_one_approval(self):
        binding = ActionBinding("pay", "acme", "/invoices/7")
        self.granted(self.gate, binding)
        other = self.open_gate()
        self.assertTrue(self.gate.consume(binding))
        # A second gate on the same file sees the row as spent: the check and
        # the update are one statement, so neither caller can win twice.
        self.assertFalse(other.consume(binding))

    def test_an_approval_that_was_never_granted_cannot_be_spent(self):
        binding = ActionBinding("pay", "acme", "/invoices/7")
        self.gate.issue(binding)
        self.assertFalse(self.gate.consume(binding))

    def test_granting_twice_is_refused(self):
        approval = self.gate.issue(ActionBinding("pay", "acme", "/invoices/7"))
        self.assertTrue(self.gate.grant(approval.token))
        self.assertFalse(self.gate.grant(approval.token))

    def test_a_denied_approval_cannot_be_spent(self):
        binding = ActionBinding("pay", "acme", "/invoices/7")
        approval = self.gate.issue(binding)
        self.assertTrue(self.gate.deny(approval.token, "the person said no"))
        self.assertFalse(self.gate.consume(binding))


class TestAnApprovalExpires(GateFixture):
    def test_an_expired_approval_cannot_be_spent(self):
        binding = ActionBinding("pay", "acme", "/invoices/7")
        self.granted(self.gate, binding, ttl_s=60)
        self.now += 61
        self.assertFalse(self.gate.consume(binding))

    def test_an_expired_approval_cannot_be_granted(self):
        approval = self.gate.issue(ActionBinding("pay", "acme", "/invoices/7"), ttl_s=60)
        self.now += 61
        self.assertFalse(self.gate.grant(approval.token))

    def test_the_boundary_is_the_expiry_not_a_guess(self):
        binding = ActionBinding("pay", "acme", "/invoices/7")
        self.granted(self.gate, binding, ttl_s=60)
        self.now += 60
        # Exactly at expiry the approval is already gone: the check is
        # ``expires_at <= now``, so there is no half-second of grace.
        self.assertFalse(self.gate.consume(binding))


class TestAnApprovalSurvivesARestart(GateFixture):
    def test_an_approval_issued_before_a_restart_can_be_spent_after_it(self):
        binding = ActionBinding("pay", "acme", "/invoices/7")
        approval = self.granted(self.gate, binding)
        self.gate.close()
        reopened = self.open_gate()
        self.assertIsNotNone(reopened.get(approval.token))
        self.assertTrue(reopened.consume(binding))

    def test_a_spent_approval_stays_spent_after_a_restart(self):
        binding = ActionBinding("pay", "acme", "/invoices/7")
        self.granted(self.gate, binding)
        self.assertTrue(self.gate.consume(binding))
        self.gate.close()
        reopened = self.open_gate()
        self.assertFalse(reopened.consume(binding))


class TestTheGateContract(GateFixture):
    def test_require_passes_only_with_a_granted_approval_for_that_request(self):
        with self.assertRaises(ApprovalDenied):
            self.gate.require("OPENAI_API_KEY", purpose="read")
        # The key name is the operation and the purpose is the target, which is
        # the mapping approve() documents.
        self.granted(self.gate, ActionBinding(operation="OPENAI_API_KEY", target="read"))
        self.gate.require("OPENAI_API_KEY", purpose="read")
        # And it is spent: the same require() is refused the second time.
        with self.assertRaises(ApprovalDenied):
            self.gate.require("OPENAI_API_KEY", purpose="read")


class TestTheAuditLog(GateFixture):
    def test_every_decision_is_recorded_in_order(self):
        binding = ActionBinding("pay", "acme", "/invoices/7")
        approval = self.gate.issue(binding)
        self.gate.grant(approval.token)
        self.gate.consume(binding)
        self.gate.consume(binding)  # a refusal, recorded like any other decision
        events = [(entry["event"], entry["decision"]) for entry in self.gate.audit.entries()]
        self.assertEqual(events, [("issue", "pending"), ("grant", "allow"),
                                  ("consume", "allow"), ("consume", "deny")])

    def test_the_chain_verifies_and_starts_at_the_genesis_hash(self):
        self.gate.issue(ActionBinding("pay", "acme", "/invoices/7"))
        ok, why = self.gate.audit.verify_chain()
        self.assertTrue(ok, why)
        self.assertEqual(self.gate.audit.entries()[0]["prev_hash"], GENESIS)

    def test_an_edited_entry_breaks_the_chain(self):
        self.gate.issue(ActionBinding("pay", "acme", "/invoices/7"))
        self.gate.issue(ActionBinding("pay", "acme", "/invoices/8"))
        self.gate._db.execute("UPDATE audit_log SET detail = 'something else' WHERE seq = 1")
        self.gate._db.commit()
        ok, why = self.gate.audit.verify_chain()
        self.assertFalse(ok)
        self.assertIn("does not hash", why)

    def test_a_deleted_entry_breaks_the_chain(self):
        for index in range(3):
            self.gate.issue(ActionBinding("pay", "acme", f"/invoices/{index}"))
        self.gate._db.execute("DELETE FROM audit_log WHERE seq = 2")
        self.gate._db.commit()
        ok, why = self.gate.audit.verify_chain()
        self.assertFalse(ok)
        self.assertIn("missing", why)

    def test_a_rehashed_entry_still_breaks_the_link(self):
        # The interesting forgery: edit a row and recompute its own hash. The
        # entry is self-consistent, and the next row still points at the old one.
        for index in range(3):
            self.gate.issue(ActionBinding("pay", "acme", f"/invoices/{index}"))
        import hashlib
        from core.approval import canonical

        rows = self.gate.audit.entries()
        forged = dict(rows[1])
        forged["detail"] = "forged"
        payload = {key: forged[key] for key in
                   ("seq", "prev_hash", "ts", "event", "decision", "subject", "detail",
                    "workflow_id", "step_index")}
        new_hash = hashlib.sha256(canonical(payload).encode("utf-8")).hexdigest()
        self.gate._db.execute("UPDATE audit_log SET detail = 'forged', entry_hash = ? WHERE seq = 2",
                              (new_hash,))
        self.gate._db.commit()
        ok, why = self.gate.audit.verify_chain()
        self.assertFalse(ok)
        self.assertIn("does not chain", why)


class TestRedactionBeforeTheWrite(GateFixture):
    def test_a_secret_never_reaches_the_disk_or_the_hash(self):
        secret = "sk-live-abcdefghijklmnopqrstuvwxyz"
        redactor = SecretRedactor({"token": secret})
        gate = self.open_gate("redacted.db", redactor=redactor)
        approval = gate.issue(ActionBinding("pay", secret, f"/invoices/{secret}"),
                              workflow_id=f"wf-{secret}")
        gate.grant(approval.token)
        gate.consume(ActionBinding("pay", secret, f"/invoices/{secret}"))
        raw = (self.root / "redacted.db").read_bytes()
        self.assertNotIn(secret.encode(), raw, "the secret reached the database file")
        for entry in gate.audit.entries():
            for field in ("subject", "detail", "workflow_id"):
                self.assertNotIn(secret, str(entry[field]))
        joined = " ".join(str(entry[field]) for entry in gate.audit.entries()
                          for field in ("subject", "detail", "workflow_id"))
        self.assertIn("[REDACTED]", joined, "the redactor never ran on what was stored")
        ok, why = gate.audit.verify_chain()
        self.assertTrue(ok, why)

    def test_the_hash_is_over_the_redacted_text(self):
        # If the hash were taken before redaction, the stored row would not hash
        # to its own entry_hash and the chain would fail on a clean log.
        secret = "sk-live-abcdefghijklmnopqrstuvwxyz"
        redactor = SecretRedactor({"token": secret})
        gate = self.open_gate("redacted2.db", redactor=redactor)
        gate.issue(ActionBinding("pay", secret, "/invoices/1"))
        ok, why = gate.audit.verify_chain()
        self.assertTrue(ok, why)


class TestTheSchemasCarryTheWorkflow(GateFixture):
    def test_workflow_and_step_are_stored_on_the_approval_and_the_audit_entry(self):
        binding = ActionBinding("pay", "acme", "/invoices/7")
        approval = self.gate.issue(binding, workflow_id="wf-9", step_index=3)
        self.assertEqual(approval.workflow_id, "wf-9")
        self.assertEqual(approval.step_index, 3)
        entry = self.gate.audit.entries()[0]
        self.assertEqual(entry["workflow_id"], "wf-9")
        self.assertEqual(entry["step_index"], 3)
        # Optional from the first day: a caller that names neither still works.
        plain = self.gate.issue(ActionBinding("pay", "acme", "/invoices/8"))
        self.assertEqual(plain.workflow_id, "")
        self.assertIsNone(plain.step_index)
        self.assertIsNone(self.gate.audit.entries()[-1]["step_index"])

    def test_an_unknown_token_is_refused_without_raising(self):
        self.assertFalse(self.gate.grant("sha256:nothing:at-all"))
        self.assertIsNone(self.gate.get("sha256:nothing:at-all"))


if __name__ == "__main__":
    unittest.main()
