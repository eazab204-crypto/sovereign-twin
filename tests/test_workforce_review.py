"""The review reads the project, not only the file.

Two questions are asked of it here, and both are answered from the project's own
syntax tree rather than from an opinion: what reaches the definitions this file
declares, and whether anything still calls a name the change removed. The second is
the one that stops a run.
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
from core.agents.sandbox import AgentContext
from core.agents.teams.engineering import MANIFEST, EngineeringAgent
from core.workforce.plan import WorkRequest, plan_for
from core.workforce.project import Project
from core.workforce.runner import RunBudget, WorkforceRunner

CALC = """def add(a, b):
    return a + b
"""

STATS = """from calc import add


def mean(values):
    return sum(values) / len(values)


def total(values):
    return add(sum(values), 0)
"""

CHECKS = """import unittest

from calc import add
from stats import total


class TestBoth(unittest.TestCase):
    def test_add(self):
        self.assertEqual(add(2, 3), 5)

    def test_total(self):
        self.assertEqual(total([2, 4]), 6)
"""

# A module that uses ``mean`` and that the tests never import. It is the reason the
# review has to read the project: renaming ``mean`` leaves every test green and this
# file broken.
APP = """from stats import mean


def report(values):
    return f"mean {mean(values)}"
"""

# The same project, with ``mean`` renamed: the checks still call the old name.
STATS_RENAMED = """from calc import add


def average(values):
    return sum(values) / len(values)


def total(values):
    return add(sum(values), 0)
"""


class AllowGate:
    def consume(self, binding) -> bool:
        return True


class FakeAudit:
    def __init__(self) -> None:
        self.events = []

    def append(self, event: str, **fields) -> None:
        self.events.append((event, fields))


class FakeRuntime:
    def __init__(self) -> None:
        self.audit = FakeAudit()
        self.redactor = None


def build(root: Path) -> Project:
    (root / "tests").mkdir(parents=True, exist_ok=True)
    (root / "calc.py").write_text(CALC, encoding="utf-8")
    (root / "stats.py").write_text(STATS, encoding="utf-8")
    (root / "tests" / "__init__.py").write_text("", encoding="utf-8")
    (root / "tests" / "check_both.py").write_text(CHECKS, encoding="utf-8")
    (root / "app.py").write_text(APP, encoding="utf-8")
    command = [sys.executable, "-m", "unittest", "-q", "tests.check_both"]
    (root / ".workforce.json").write_text(json.dumps({"test_command": command}),
                                         encoding="utf-8")
    return Project.open(root, command)


class ReviewTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="workforce-review-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.project = build(self.root)
        self.agent = EngineeringAgent()

    def review(self, path: str, removed=None):
        context = AgentContext(MANIFEST, workspace_root=self.root)
        inputs = {"action": "review", "path": path}
        if removed is not None:
            inputs["removed"] = removed
        return self.agent.run(context, inputs)


class TestTheReviewReadsTheProject(ReviewTestCase):
    def test_it_names_the_call_sites_that_reach_a_definition(self):
        result = self.review("stats.py")
        self.assertTrue(result.ok, result.error)
        references = {item["name"]: item for item in result.output["reviewed"]["references"]}
        self.assertIn("mean", references)
        self.assertGreaterEqual(references["mean"]["callers"], 1)
        self.assertIn("app.py", references["mean"]["files"])

    def test_every_definition_in_the_file_is_reported_even_with_no_callers(self):
        (self.root / "calc.py").write_text(
            "def add(a, b):\n    return a + b\n\n\ndef unused(a):\n    return a\n",
            encoding="utf-8")
        result = self.review("calc.py")
        references = {item["name"]: item for item in result.output["reviewed"]["references"]}
        self.assertEqual(references["unused"]["callers"], 0)
        self.assertEqual(references["unused"]["files"], [])

    def test_a_removed_name_that_is_still_called_is_a_regression(self):
        (self.root / "stats.py").write_text(STATS_RENAMED, encoding="utf-8")
        result = self.review("stats.py", removed=["mean"])
        regressions = result.output["reviewed"]["regressions"]
        self.assertEqual([item["name"] for item in regressions], ["mean"])
        self.assertIn("app.py", json.dumps(regressions))

    def test_a_removed_name_nothing_calls_is_not_a_regression(self):
        (self.root / "calc.py").write_text("def multiply(a, b):\n    return a * b\n",
                                           encoding="utf-8")
        result = self.review("calc.py", removed=["subtract"])
        self.assertEqual(result.output["reviewed"]["regressions"], [])


class TestTheRunStopsOnARegression(ReviewTestCase):
    def runner(self):
        registry = SubAgentRegistry()
        registry.register(EngineeringAgent())
        bridge = SubAgentBridge(registry=registry, runtime=FakeRuntime(), gate=AllowGate())
        return WorkforceRunner(bridge=bridge, project=self.project, commit_message="rename",
                               budget=RunBudget())

    def test_a_rename_the_tests_never_notice_is_caught_by_the_review(self):
        # The tests do not import app.py, so the rename leaves them green: this is
        # the case a review of one file cannot see and the project's map can.
        outcome = self.runner().run(plan_for(WorkRequest(
            objective="give mean a clearer name", path="stats.py", change=STATS_RENAMED)))
        self.assertFalse(outcome.completed)
        self.assertEqual(outcome.stopped_at, "review")
        self.assertIn("regression", outcome.stopped_because)
        self.assertIn("mean", outcome.stopped_because)
        self.assertIsNone(outcome.record.state_of("commit"))
        self.assertFalse((self.root / ".workforce" / "commits").exists())

    def test_a_change_that_breaks_nothing_reaches_its_commit(self):
        fixed = STATS.replace("sum(values) / len(values)", "sum(values) / max(1, len(values))")
        outcome = self.runner().run(plan_for(WorkRequest(
            objective="guard the empty list", path="stats.py", change=fixed)))
        self.assertTrue(outcome.completed, outcome.stopped_because)
        self.assertEqual(outcome.record.state_of("commit"), "committed")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
