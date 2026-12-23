"""The guards that keep a run from destroying work that is already there.

Criterion 9 asks for safe git operations that preserve existing work, and the
demonstration is a refusal with a reason. These tests use a real repository, made in
a temporary directory, because a guard tested against a mock of git is a guard
tested against somebody's idea of git.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from core.agents.orchestrator import SubAgentBridge
from core.agents.registry import SubAgentRegistry
from core.agents.teams.engineering import EngineeringAgent
from unittest import mock

from core.workforce.gitguard import (GitRefusal, GitState, refuse_a_dirty_target,
                                     refuse_an_existing_branch, refuse_a_moved_file)
from core.workforce.plan import WorkRequest, plan_for
from core.workforce.project import Project
from core.workforce.runner import RunBudget, WorkforceRunner

BROKEN = "def add(a, b):\n    return a - b\n"
FIXED = "def add(a, b):\n    return a + b\n"
TEST_FILE = """import unittest
from calc import add


class TestAdd(unittest.TestCase):
    def test_adds(self):
        self.assertEqual(add(2, 3), 5)
"""


class AllowGate:
    def consume(self, binding) -> bool:
        return True


class FakeAudit:
    def append(self, event: str, **fields) -> None:
        pass


class FakeRuntime:
    def __init__(self) -> None:
        self.audit = FakeAudit()
        self.redactor = None


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=str(root), check=True, capture_output=True,
                   text=True)


def build_repo(root: Path) -> Project:
    """A real repository with the broken module committed."""
    (root / "tests").mkdir(parents=True, exist_ok=True)
    (root / "calc.py").write_text(BROKEN, encoding="utf-8")
    (root / "tests" / "__init__.py").write_text("", encoding="utf-8")
    (root / "tests" / "test_calc.py").write_text(TEST_FILE, encoding="utf-8")
    command = [sys.executable, "-m", "unittest", "-q", "tests.test_calc"]
    (root / ".workforce.json").write_text(json.dumps({"test_command": command}),
                                         encoding="utf-8")
    git(root, "init", "-q", "-b", "main")
    git(root, "-c", "user.email=t@example.com", "-c", "user.name=t", "add", "-A")
    git(root, "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-q",
        "-m", "the project as it is")
    return Project.open(root, command)


class GitTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="workforce-git-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.project = build_repo(self.root)
        self.state = GitState.read(self.project)


class TestTheGuardsReadRealGitState(GitTestCase):
    def test_a_clean_repository_is_reported_as_clean(self):
        self.assertTrue(self.state.is_repo)
        self.assertEqual(self.state.dirty, ())
        self.assertEqual(self.state.branch, "main")
        self.assertEqual(len(self.state.head_sha), 40)
        self.assertIn("main", self.state.branches)

    def test_an_uncommitted_change_makes_the_file_dirty(self):
        (self.root / "calc.py").write_text(BROKEN + "\n# somebody was mid-edit\n",
                                           encoding="utf-8")
        state = GitState.read(self.project)
        self.assertIn("calc.py", state.dirty)
        with self.assertRaises(GitRefusal) as caught:
            refuse_a_dirty_target(state, "calc.py")
        self.assertIn("not committed", str(caught.exception))

    def test_a_clean_file_is_not_refused(self):
        refuse_a_dirty_target(self.state, "calc.py")  # does not raise

    def test_an_existing_branch_is_refused(self):
        with self.assertRaises(GitRefusal) as caught:
            refuse_an_existing_branch(self.state, "main")
        self.assertIn("already exists", str(caught.exception))

    def test_a_new_branch_name_is_not_refused(self):
        refuse_an_existing_branch(self.state, "phase-2-workforce")  # does not raise

    def test_a_file_that_moved_after_its_review_is_refused(self):
        with self.assertRaises(GitRefusal) as caught:
            refuse_a_moved_file(self.state, "calc.py", "a" * 64, "b" * 64)
        self.assertIn("changed after it was reviewed", str(caught.exception))

    def test_a_folder_that_is_not_a_repository_says_so(self):
        plain = Path(tempfile.mkdtemp(prefix="workforce-nogit-"))
        self.addCleanup(shutil.rmtree, plain, True)
        (plain / "calc.py").write_text("x\n", encoding="utf-8")
        project = Project.open(plain, [sys.executable, "-m", "unittest"])
        state = GitState.read(project)
        self.assertFalse(state.is_repo)
        self.assertIn("no git repository", state.reason)
        # No repository means no committed work to protect, so nothing is refused.
        refuse_a_dirty_target(state, "calc.py")


class TestItFailsClosedWhenItCannotSee(GitTestCase):
    def test_a_reviewed_file_that_disappeared_is_refused(self):
        # The reviewed digest is known and the file is gone: sha256 returns None, and
        # None used to slip past the comparison.
        (self.root / "calc.py").unlink()
        with self.assertRaises(GitRefusal) as caught:
            refuse_a_moved_file(self.state, "calc.py", "a" * 64, None)
        self.assertIn("disappeared", str(caught.exception))

    def test_a_file_that_changed_is_still_refused(self):
        with self.assertRaises(GitRefusal) as caught:
            refuse_a_moved_file(self.state, "calc.py", "a" * 64, "b" * 64)
        self.assertIn("changed after it was reviewed", str(caught.exception))

    def test_a_file_that_did_not_move_is_not_refused(self):
        refuse_a_moved_file(self.state, "calc.py", "a" * 64, "a" * 64)  # does not raise

    def test_a_git_status_failure_is_not_a_clean_tree(self):
        import os
        from unittest import mock

        # Every other git call still works; only status fails, which is the shape of a
        # locked index or a broken repository.
        real_git = self.state

        def fake_git(project, *args, timeout=20.0):
            if args[:2] == ("status", "--porcelain"):
                return 128, "fatal: index file smaller than expected"
            return 0, "true"

        with mock.patch("core.workforce.gitguard._git", side_effect=fake_git):
            state = GitState.read(self.project)
        self.assertFalse(state.ok)
        self.assertIn("git status failed", state.reason)
        with self.assertRaises(GitRefusal) as caught:
            refuse_a_dirty_target(state, "calc.py")
        self.assertIn("cannot be checked", str(caught.exception))

    def test_a_git_that_cannot_be_asked_is_not_a_repository_with_nothing_to_protect(self):
        from unittest import mock

        def broken_git(project, *args, timeout=20.0):
            return 127, "OSError: git not found"

        with mock.patch("core.workforce.gitguard._git", side_effect=broken_git):
            state = GitState.read(self.project)
        self.assertFalse(state.ok)
        self.assertIn("could not be asked", state.reason)
        with self.assertRaises(GitRefusal):
            refuse_an_existing_branch(state, "phase-2-workforce")

    def test_a_folder_with_no_repository_is_still_allowed(self):
        plain = Path(tempfile.mkdtemp(prefix="workforce-nogit2-"))
        self.addCleanup(shutil.rmtree, plain, True)
        (plain / "calc.py").write_text("x\n", encoding="utf-8")
        project = Project.open(plain, [sys.executable, "-m", "unittest"])
        state = GitState.read(project)
        self.assertFalse(state.is_repo)
        self.assertTrue(state.ok, state.reason)
        refuse_a_dirty_target(state, "calc.py")  # no committed work to protect


class TestTheRunRefusesToOverwriteWork(GitTestCase):
    def runner(self, pull_request=None):
        registry = SubAgentRegistry()
        registry.register(EngineeringAgent())
        bridge = SubAgentBridge(registry=registry, runtime=FakeRuntime(), gate=AllowGate())
        return WorkforceRunner(bridge=bridge, project=self.project, commit_message="fix add",
                               budget=RunBudget(), pull_request=pull_request)

    def test_a_dirty_file_stops_the_run_before_it_is_written(self):
        (self.root / "calc.py").write_text(BROKEN + "\n# mid-edit\n", encoding="utf-8")
        outcome = self.runner().run(plan_for(WorkRequest(objective="fix add", path="calc.py",
                                                         change=FIXED)))
        self.assertFalse(outcome.completed)
        self.assertEqual(outcome.stopped_at, "edit")
        self.assertIn("not committed", outcome.stopped_because)
        # The mid-edit work is exactly as it was.
        self.assertEqual((self.root / "calc.py").read_text(encoding="utf-8"),
                         BROKEN + "\n# mid-edit\n")

    def test_a_branch_that_already_exists_stops_the_pull_request(self):
        outcome = self.runner({"base": "main", "head": "main", "title": "t",
                               "body": "b"}).run(plan_for(WorkRequest(
            objective="fix add", path="calc.py", change=FIXED)))
        self.assertFalse(outcome.completed)
        self.assertEqual(outcome.stopped_at, "commit")
        self.assertIn("already exists", outcome.stopped_because)
        self.assertFalse((self.root / ".workforce" / "pulls").exists())

    def test_a_file_that_disappears_before_sealing_stops_the_commit(self):
        # The review reads the file, then it is deleted before the commit is sealed.
        # The run must not prepare a commit over a file it no longer has.
        original = EngineeringAgent.run

        def run_then_delete(agent, context, inputs):
            result = original(agent, context, inputs)
            if str(inputs.get("action")) == "review":
                (self.root / "calc.py").unlink()
            return result

        with mock.patch.object(EngineeringAgent, "run", run_then_delete):
            outcome = self.runner().run(plan_for(WorkRequest(
                objective="fix add", path="calc.py", change=FIXED)))
        self.assertFalse(outcome.completed)
        self.assertEqual(outcome.stopped_at, "commit")
        # Two fail-closed paths can catch this and both are correct: the commit action
        # will not read a file that is gone, and the seal will not bind a digest to a
        # file that disappeared. Either way nothing is prepared.
        self.assertTrue(
            "disappeared" in outcome.stopped_because
            or "not a file in the project" in outcome.stopped_because,
            outcome.stopped_because)
        self.assertFalse((self.root / ".workforce" / "commits").exists())

    def test_a_clean_repository_reaches_its_commit_and_its_pull_request(self):
        outcome = self.runner({"base": "main", "head": "phase-2-workforce", "title": "t",
                               "body": "b"}).run(plan_for(WorkRequest(
            objective="fix add", path="calc.py", change=FIXED)))
        self.assertTrue(outcome.completed, outcome.stopped_because)
        self.assertEqual(outcome.record.sealed["pull_request_opened"], False)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
