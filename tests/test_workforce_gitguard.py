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

    def test_a_clean_repository_reaches_its_commit_and_its_pull_request(self):
        outcome = self.runner({"base": "main", "head": "phase-2-workforce", "title": "t",
                               "body": "b"}).run(plan_for(WorkRequest(
            objective="fix add", path="calc.py", change=FIXED)))
        self.assertTrue(outcome.completed, outcome.stopped_because)
        self.assertEqual(outcome.record.sealed["pull_request_opened"], False)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
