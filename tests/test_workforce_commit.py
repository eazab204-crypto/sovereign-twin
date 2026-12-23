"""A change bound to the run that proves it, and a pull request prepared, not opened.

The point of these tests is the binding: change the run behind a commit and the
commit's id changes; change a file's diff and the id changes. A commit that can keep
its id while its evidence moves is a commit that can be passed off as tested when the
run it names was a different one.
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from core.agents.orchestrator import SubAgentBridge
from core.agents.registry import SubAgentRegistry
from core.agents.teams.engineering import EngineeringAgent
from core.workforce.commit import CommitError, VerifiedCommit
from core.workforce.plan import WorkRequest, plan_for
from core.workforce.project import Project
from core.workforce.record import WorkRecord
from core.workforce.runner import RunBudget, WorkforceRunner
from tests.test_workforce_plan_record import (BROKEN, FIXED, WRONG_FIX, AllowGate, FakeRuntime,
                                              build_project)


def record_with(run_evidence=None, diff="--- a/calc.py\n+++ b/calc.py\n", reviewed="a" * 64):
    """A record that has already been through write, run, review and commit."""
    from core.workforce.plan import Step

    record = WorkRecord(objective="fix add", clock=lambda: 1.0)
    edit = Step(step_id="edit", capability="code_edit", summary="write", path="calc.py")
    record.propose(edit)
    record.advance("edit", "written", role="code_edit", evidence={
        "path": "calc.py", "sha256": "a" * 64, "before_sha256": "b" * 64, "diff": diff})
    verify = Step(step_id="verify", capability="code_verify", summary="run")
    record.propose(verify)
    evidence = {"command": ["python3", "-m", "unittest"], "exit_code": 0, "passed": True,
                "path": "calc.py", "paths": ["calc.py"], "stdout_sha256": "c" * 64}
    evidence.update(run_evidence or {})
    record.advance("verify", "tested", role="code_verify", evidence=evidence)
    review = Step(step_id="review", capability="code_review", summary="read", path="calc.py")
    record.propose(review)
    record.advance("review", "reviewed", role="code_review",
                   evidence={"path": "calc.py", "sha256": reviewed})
    commit = Step(step_id="commit", capability="commit_prepare", summary="prepare")
    record.propose(commit)
    record.advance("commit", "committed", role="commit_prepare", evidence={
        "commit_id": "x", "message": "fix add", "patch": "p",
        "files": [{"path": "calc.py", "sha256": "a" * 64}]})
    return record


class TestTheCommitIsBoundToItsEvidence(unittest.TestCase):
    def test_a_complete_record_builds_a_verified_commit(self):
        verified = VerifiedCommit.build(record_with(), "fix add")
        self.assertEqual(len(verified.commit_id), 64)
        self.assertEqual([item["path"] for item in verified.files], ["calc.py"])
        self.assertEqual(verified.run["command"], ["python3", "-m", "unittest"])
        self.assertEqual(verified.run["stdout_sha256"], "c" * 64)
        self.assertIn("a/calc.py", verified.patch())

    def test_a_different_run_is_a_different_commit(self):
        first = VerifiedCommit.build(record_with(), "fix add").commit_id
        second = VerifiedCommit.build(record_with({"stdout_sha256": "d" * 64}), "fix add").commit_id
        self.assertNotEqual(first, second, "the id did not change with the run behind it")

    def test_a_different_diff_is_a_different_commit(self):
        first = VerifiedCommit.build(record_with(), "fix add").commit_id
        second = VerifiedCommit.build(record_with(diff="--- a/calc.py\n+++ b/calc.py\n@@\n"),
                                      "fix add").commit_id
        self.assertNotEqual(first, second)

    def test_a_run_that_did_not_exit_zero_cannot_be_verified(self):
        # The record already refuses a red run as a tested step, so this builds the
        # case the record lets through: a "passed" claim whose exit code disagrees
        # with it. The commit refuses that too rather than trusting the flag.
        with self.assertRaises(CommitError) as caught:
            VerifiedCommit.build(record_with({"exit_code": 2}), "fix add")
        self.assertIn("did not pass", str(caught.exception))

    def test_a_commit_over_two_files_needs_one_run_that_covers_both(self):
        record = record_with()
        # The run covers calc.py only, and the commit now names a second file.
        committed = record.evidence_for("commit", "committed")
        record.refusals.append({"step_id": "commit", "role": "test", "reason": "probe",
                                "evidence": {}, "at": 1.0})
        record.transitions[-1].evidence["files"] = [
            {"path": "calc.py", "sha256": "a" * 64},
            {"path": "stats.py", "sha256": "e" * 64},
        ]
        with self.assertRaises(CommitError) as caught:
            VerifiedCommit.build(record, "fix add")
        self.assertIn("stats.py", str(caught.exception))

    def test_a_commit_with_no_prepared_commit_is_refused(self):
        empty = WorkRecord(objective="x", clock=lambda: 1.0)
        with self.assertRaises(CommitError):
            VerifiedCommit.build(empty, "m")

    def test_a_commit_with_no_message_is_refused(self):
        with self.assertRaises(CommitError):
            VerifiedCommit.build(record_with(), "   ")


class TestThePullRequestIsPreparedAndNotOpened(unittest.TestCase):
    def test_the_payload_names_the_branch_base_and_commit(self):
        verified = VerifiedCommit.build(record_with(), "fix add")
        payload = verified.pull_request(base="main", head="phase-2-workforce",
                                       title="calc: add adds", body="why")
        self.assertEqual(payload["base"], "main")
        self.assertEqual(payload["head"], "phase-2-workforce")
        self.assertEqual(payload["commit_id"], verified.commit_id)
        self.assertEqual(payload["files"], ["calc.py"])
        self.assertEqual(payload["run"]["exit_code"], 0)

    def test_the_payload_says_it_is_not_opened(self):
        payload = VerifiedCommit.build(record_with(), "fix add").pull_request(
            base="main", head="b", title="t", body="b")
        self.assertFalse(payload["opened"])

    def test_a_payload_with_no_title_is_refused(self):
        verified = VerifiedCommit.build(record_with(), "fix add")
        with self.assertRaises(CommitError) as caught:
            verified.pull_request(base="main", head="b", title="  ", body="b")
        self.assertIn("title", str(caught.exception))


class TestTheRunSealsWhatItProved(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="workforce-seal-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.project = build_project(self.root)

    def runner(self, pull_request=None):
        registry = SubAgentRegistry()
        registry.register(EngineeringAgent())
        bridge = SubAgentBridge(registry=registry, runtime=FakeRuntime(), gate=AllowGate())
        return WorkforceRunner(bridge=bridge, project=self.project,
                               commit_message="fix add", budget=RunBudget(),
                               pull_request=pull_request)

    def test_a_completed_run_writes_the_evidence_bundle(self):
        outcome = self.runner().run(plan_for(WorkRequest(objective="fix add", path="calc.py",
                                                         change=FIXED)))
        self.assertTrue(outcome.completed, outcome.stopped_because)
        commit_id = outcome.record.sealed["commit_id"]
        stored = self.root / ".workforce" / "commits" / f"{commit_id[:12]}.json"
        self.assertTrue(stored.is_file(), stored)
        bundle = json.loads(stored.read_text(encoding="utf-8"))
        self.assertEqual(bundle["commit_id"], commit_id)
        self.assertEqual(bundle["run"]["exit_code"], 0)
        self.assertTrue(bundle["files"][0]["diff"].strip())

    def test_a_pull_request_is_prepared_when_the_caller_asks_for_one(self):
        outcome = self.runner({"base": "main", "head": "phase-2-workforce",
                               "title": "calc: add adds", "body": "the defect and the run"}
                              ).run(plan_for(WorkRequest(objective="fix add", path="calc.py",
                                                         change=FIXED)))
        self.assertTrue(outcome.completed, outcome.stopped_because)
        sealed = outcome.record.sealed
        self.assertFalse(sealed["pull_request_opened"])
        stored = Path(self.root / sealed["pull_request"])
        self.assertTrue(stored.is_file(), stored)
        payload = json.loads(stored.read_text(encoding="utf-8"))
        self.assertEqual(payload["head"], "phase-2-workforce")
        self.assertFalse(payload["opened"])

    def test_no_pull_request_is_prepared_when_none_was_asked_for(self):
        outcome = self.runner().run(plan_for(WorkRequest(objective="fix add", path="calc.py",
                                                         change=FIXED)))
        self.assertTrue(outcome.completed, outcome.stopped_because)
        self.assertNotIn("pull_request", outcome.record.sealed)
        self.assertFalse((self.root / ".workforce" / "pulls").exists())

    def test_a_run_that_stops_before_a_commit_seals_nothing(self):
        # A body the derivation refuses and no repair callable: the run stops at the
        # verify step, so there is no commit to seal.
        outcome = self.runner({"base": "main", "head": "b", "title": "t", "body": "b"}
                              ).run(plan_for(WorkRequest(
                                  objective="fix add", path="calc.py",
                                  change="def add(a, b):\n    total = a * b\n    return total\n")))
        self.assertFalse(outcome.completed)
        self.assertEqual(outcome.record.sealed, {})
        self.assertFalse((self.root / ".workforce" / "pulls").exists())


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
