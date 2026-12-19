"""4C-3b: a durable approval gate and a hash-chained audit log.

The four gates that shipped before this pass are in-memory: they answer, and the
answer is gone with the process. These tests are about the durable form - an
approval bound to one action, spendable once, surviving a restart, and a record
of every decision that can be checked afterwards.
"""
from __future__ import annotations

import concurrent.futures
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
        # Both files: in WAL mode the rows are in -wal until a checkpoint, so
        # reading the main file alone proved nothing about what was on the disk.
        for suffix in ("", "-wal"):
            path = self.root / f"redacted.db{suffix}"
            if path.exists():
                self.assertNotIn(secret.encode(), path.read_bytes(),
                                 f"the secret reached {path.name}")
        for entry in gate.audit.entries():
            for field in ("subject", "detail", "workflow_id"):
                self.assertNotIn(secret, str(entry[field]))
        joined = " ".join(str(entry[field]) for entry in gate.audit.entries()
                          for field in ("subject", "detail", "workflow_id"))
        self.assertIn("[REDACTED]", joined, "the redactor never ran on what was stored")
        ok, why = gate.audit.verify_chain()
        self.assertTrue(ok, why)

    def test_a_direct_append_is_redacted_too(self):
        # The gate redacts what it hands to the log; the log has to redact what
        # it is given directly, or the guard only holds for one caller.
        secret = "sk-live-abcdefghijklmnopqrstuvwxyz"
        log = AuditLog(self.root / "direct.db", redactor=SecretRedactor({"token": secret}))
        self.addCleanup(log.close)
        log.append("issue", decision="pending", subject=secret, detail=secret,
                   workflow_id=secret)
        entry = log.entries()[0]
        self.assertNotIn(secret, str(entry))
        self.assertIn("[REDACTED]", entry["subject"])
        log.close()
        for suffix in ("", "-wal"):
            path = self.root / f"direct.db{suffix}"
            if path.exists():
                self.assertNotIn(secret.encode(), path.read_bytes())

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


class TestTheTtlCheck(unittest.TestCase):
    """One helper, used by the constructor and by issue()."""

    def setUp(self) -> None:
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.root = Path(self._dir.name)

    def gate(self, **kwargs: object) -> DurableApprovalGate:
        gate = DurableApprovalGate(self.root / "ttl.db", **kwargs)  # type: ignore[arg-type]
        self.addCleanup(gate.close)
        return gate

    def test_nan_inf_and_bool_are_refused_by_the_constructor(self):
        for bad in (float("nan"), float("inf"), True, 0, -1, "60"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    self.gate(ttl_s=bad)

    def test_nan_inf_and_bool_are_refused_by_issue(self):
        gate = self.gate()
        for bad in (float("nan"), float("inf"), True, 0, -1):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    gate.issue(ActionBinding("pay", "acme", "/7"), ttl_s=bad)
        # A good value still works, and the row is really there.
        approval = gate.issue(ActionBinding("pay", "acme", "/7"), ttl_s=60)
        self.assertGreater(approval.expires_at, approval.issued_at)


class TestTheStoreHoldsNoSecret(GateFixture):
    def test_the_action_is_redacted_in_the_store_and_the_digest_is_not(self):
        secret = "sk-live-abcdefghijklmnopqrstuvwxyz"
        redactor = SecretRedactor({"token": secret})
        gate = self.open_gate("secret.db", redactor=redactor)
        binding = ActionBinding("pay", secret, f"/invoices/{secret}")
        approval = gate.issue(binding, workflow_id=f"wf-{secret}")
        stored = gate.get(approval.token)
        self.assertNotIn(secret, stored.binding.target)
        self.assertNotIn(secret, stored.binding.path)
        self.assertNotIn(secret, stored.workflow_id)
        # The digest is over what was asked for, so the approval still binds.
        self.assertEqual(approval.digest, binding.digest())
        self.assertTrue(gate.grant(approval.token))
        self.assertTrue(gate.consume(binding))

    def test_the_secret_is_not_in_the_database_files(self):
        # The old test read only the main file and passed: in WAL mode the rows
        # were in -wal, so it proved nothing about what was on the disk.
        secret = "sk-live-abcdefghijklmnopqrstuvwxyz"
        redactor = SecretRedactor({"token": secret})
        gate = self.open_gate("secret2.db", redactor=redactor)
        binding = ActionBinding("pay", secret, f"/invoices/{secret}")
        approval = gate.issue(binding, workflow_id=f"wf-{secret}")
        gate.grant(approval.token)
        gate.consume(binding)
        gate.close()
        for suffix in ("", "-wal", "-shm"):
            path = self.root / f"secret2.db{suffix}"
            if path.exists():
                self.assertNotIn(secret.encode(), path.read_bytes(),
                                 f"the secret is in {path.name}")


class TestParallelUse(GateFixture):
    def test_parallel_appends_from_two_logs_lose_nothing(self):
        # Two objects on one file, four threads each: the old code read the same
        # seq twice and the second insert died on the unique constraint.
        first = AuditLog(self.root / "shared.db")
        second = AuditLog(self.root / "shared.db")
        self.addCleanup(first.close)
        self.addCleanup(second.close)

        def work(pair):
            log, index = pair
            log.append("issue", decision="pending", subject=f"s{index}")
            return index

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(work, [(first if i % 2 else second, i) for i in range(120)]))
        ok, why = first.verify_chain()
        self.assertTrue(ok, why)
        self.assertEqual(len(first.entries()), 120)

    def test_two_gates_spend_one_approval_once_in_parallel(self):
        binding = ActionBinding("pay", "acme", "/invoices/7")
        self.granted(self.gate, binding)
        other = self.open_gate()
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda gate: gate.consume(binding), [self.gate, other]))
        self.assertEqual(sorted(results), [False, True], results)


class TestTheReadPaths(GateFixture):
    def test_a_pending_approval_does_not_shadow_a_granted_one(self):
        binding = ActionBinding("pay", "acme", "/invoices/7")
        self.granted(self.gate, binding, workflow_id="wf-first")
        # A newer pending approval for the same action used to be picked by
        # ORDER BY issued_at DESC and refused as "never granted".
        self.gate.issue(binding, workflow_id="wf-second")
        self.assertTrue(self.gate.consume(binding))

    def test_a_limit_of_zero_returns_nothing(self):
        self.gate.issue(ActionBinding("pay", "acme", "/invoices/7"))
        self.assertEqual(self.gate.audit.entries(limit=0), [])
        self.assertEqual(len(self.gate.audit.entries(limit=1)), 1)

    def test_closing_a_gate_does_not_close_a_shared_log(self):
        shared = AuditLog(self.root / "shared2.db")
        self.addCleanup(shared.close)
        gate = self.open_gate("shared2.db", audit=shared)
        gate.issue(ActionBinding("pay", "acme", "/invoices/7"))
        gate.close()
        shared.append("issue", decision="pending", subject="after the gate closed")
        self.assertEqual(len(shared.entries()), 2)

    def test_the_audit_carries_a_reference_and_not_the_token(self):
        binding = ActionBinding("pay", "acme", "/invoices/7")
        approval = self.granted(self.gate, binding)
        self.gate.consume(binding)
        for entry in self.gate.audit.entries():
            self.assertNotIn(approval.token, str(entry["subject"]) + str(entry["detail"]))
            self.assertNotIn(approval.nonce, str(entry["subject"]) + str(entry["detail"]))

    def test_the_workflow_is_on_every_event(self):
        binding = ActionBinding("pay", "acme", "/invoices/7")
        approval = self.gate.issue(binding, workflow_id="wf-9", step_index=2)
        self.gate.grant(approval.token)
        self.gate.consume(binding)
        events = [(entry["event"], entry["workflow_id"], entry["step_index"])
                  for entry in self.gate.audit.entries()]
        self.assertEqual(events, [("issue", "wf-9", 2), ("grant", "wf-9", 2),
                                  ("consume", "wf-9", 2)])

    def test_a_failed_audit_write_rolls_the_approval_back(self):
        # The approval and its record are one transaction when they share a
        # file: a decision that cannot be recorded does not happen.
        binding = ActionBinding("pay", "acme", "/invoices/7")
        self.granted(self.gate, binding)
        original = self.gate.audit._append_locked

        def broken(*args: object, **kwargs: object):
            raise RuntimeError("the audit log is unavailable")

        self.gate.audit._append_locked = broken  # type: ignore[assignment]
        with self.assertRaises(RuntimeError):
            self.gate.consume(binding)
        self.gate.audit._append_locked = original  # type: ignore[assignment]
        self.assertTrue(self.gate.consume(binding), "the approval was spent anyway")


class TestTheDiffstatCheck(unittest.TestCase):
    """The check that a stat block and the diff beside it describe one range.

    A document can carry a block from one range next to a diff from another and
    look right: the numbers are each correct, and thirty lines apart. These tests
    are the proof that the check refuses that pair.
    """

    BLOCK = (
        " README.md          | 14 ++++++++++++--\n"
        " core/approval.py   | 11 ++++++++++-\n"
        " tests/x.py         |  3 ++-\n"
        " 3 files changed, 22 insertions(+), 6 deletions(-)\n"
    )

    def test_a_block_that_adds_up_passes(self):
        from tools.verify_diffstat import check

        ok, why = check(self.BLOCK)
        self.assertTrue(ok, why)
        self.assertIn("3 files", why)

    def test_a_block_whose_rows_do_not_match_its_totals_is_refused(self):
        from tools.verify_diffstat import check

        mismatched = self.BLOCK.replace("3 files changed", "4 files changed")
        ok, why = check(mismatched)
        self.assertFalse(ok)
        self.assertIn("4 files", why)

    def test_a_block_from_another_range_is_refused_even_when_it_adds_up(self):
        from tools.verify_diffstat import check

        other = (
            " README.md          | 14 ++++++++++++--\n"
            " 1 file changed, 12 insertions(+), 2 deletions(-)\n"
        )
        ok, why = check(self.BLOCK, expected=other)
        self.assertFalse(ok)
        self.assertIn("not git's output", why)

    def test_a_header_that_names_another_range_is_refused(self):
        from tools.verify_diffstat import check

        ok, why = check(self.BLOCK, range_named="0c7d3cc..HEAD", range_used="0c7d3cc..abc1234")
        self.assertFalse(ok)
        self.assertIn("names", why)
        ok, why = check(self.BLOCK, range_named="0c7d3cc..HEAD", range_used="0c7d3cc..HEAD")
        self.assertTrue(ok, why)

    def test_the_block_and_the_range_it_names_have_to_be_one_claim(self):
        # The defect this closes: the block was git's output for one commit while
        # the header named the previous one, so the command a reviewer would run
        # returned a different file count from the block in front of him.
        from tools.verify_diffstat import check

        ok, why = check(self.BLOCK, expected=self.BLOCK, range_named="a..HEAD",
                        range_used="a..593ef6a")
        self.assertFalse(ok)

    def test_a_block_with_no_totals_line_is_refused(self):
        from tools.verify_diffstat import check

        ok, why = check(" README.md | 3 +++\n")
        self.assertFalse(ok)
        self.assertIn("no totals line", why)


if __name__ == "__main__":
    unittest.main()
