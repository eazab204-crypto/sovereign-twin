"""The plan, the roster it implies, the record of the run, and the run itself.

The run tests use the real registry, the real bridge and a real project with a
real defect: the failure the runner reads is a real test failure from a real
process, because a mocked run would prove nothing about the thing this file is for.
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
from core.workforce.plan import (CAPABILITIES, PlanError, Step, WorkPlan, WorkRequest,
                                 plan_for, roster_for)
from core.workforce.project import Project
from core.workforce.record import RecordError, WorkRecord
from core.workforce.runner import RunBudget, WorkforceRunner

BROKEN = "def add(a, b):\n    return a - b\n"
WRONG_FIX = "def add(a, b):\n    return a * b\n"
FIXED = "def add(a, b):\n    return a + b\n"
TEST_FILE = """import unittest
from calc import add


class TestAdd(unittest.TestCase):
    def test_adds(self):
        self.assertEqual(add(2, 3), 5)
"""


class AllowGate:
    """A gate that says yes, and counts what it was asked."""

    def __init__(self) -> None:
        self.asked = []

    def consume(self, binding) -> bool:
        self.asked.append(binding)
        return True


class DenyGate:
    """A gate with no approval behind it: the owner has not answered."""

    def __init__(self) -> None:
        self.asked = []

    def consume(self, binding) -> bool:
        self.asked.append(binding)
        return False

    def issue(self, binding, *, workflow_id: str = "") -> None:
        self.asked.append(("issued", binding, workflow_id))


class FakeAudit:
    def __init__(self) -> None:
        self.events = []

    def append(self, event: str, **fields) -> None:
        self.events.append((event, fields))


class FakeRuntime:
    def __init__(self) -> None:
        self.audit = FakeAudit()
        self.redactor = None


TWO_MODULE_TESTS = """import unittest

from calc import add
from stats import mean


class TestBoth(unittest.TestCase):
    def test_add_adds(self):
        self.assertEqual(add(2, 3), 5)

    def test_mean(self):
        self.assertEqual(mean([2, 4]), 3)
"""

BROKEN_STATS = """def mean(values):
    # The defect: one more than the number of values, so the mean is wrong.
    return sum(values) / (len(values) + 1)
"""

FIXED_STATS = """def mean(values):
    return sum(values) / len(values)
"""


def build_two_module_project(root: Path) -> Project:
    (root / "tests").mkdir(parents=True, exist_ok=True)
    (root / "calc.py").write_text(BROKEN, encoding="utf-8")
    (root / "stats.py").write_text(BROKEN_STATS, encoding="utf-8")
    (root / "tests" / "__init__.py").write_text("", encoding="utf-8")
    (root / "tests" / "check_both.py").write_text(TWO_MODULE_TESTS, encoding="utf-8")
    command = [sys.executable, "-m", "unittest", "-q", "tests.check_both"]
    (root / ".workforce.json").write_text(json.dumps({"test_command": command}),
                                          encoding="utf-8")
    return Project.open(root, command)


def build_project(root: Path) -> Project:
    (root / "tests").mkdir(parents=True, exist_ok=True)
    (root / "calc.py").write_text(BROKEN, encoding="utf-8")
    (root / "tests" / "__init__.py").write_text("", encoding="utf-8")
    (root / "tests" / "test_calc.py").write_text(TEST_FILE, encoding="utf-8")
    (root / ".workforce.json").write_text(json.dumps(
        {"test_command": [sys.executable, "-m", "unittest", "-q", "tests.test_calc"]}),
        encoding="utf-8")
    return Project.open(root, [sys.executable, "-m", "unittest", "-q", "tests.test_calc"])


class TestTheRosterFollowsThePlan(unittest.TestCase):
    def test_a_request_with_nothing_to_write_runs_one_role(self):
        plan = plan_for(WorkRequest(objective="read the module", path="calc.py", verify=False))
        self.assertEqual(roster_for(plan), ("code_inspect",))
        self.assertEqual([step.step_id for step in plan.steps], ["inspect"])

    def test_a_full_change_plans_the_five_phases_in_order(self):
        plan = plan_for(WorkRequest(objective="fix add", path="calc.py", change=FIXED))
        self.assertEqual([step.step_id for step in plan.steps],
                         ["inspect", "edit", "verify", "review", "commit"])
        self.assertEqual(roster_for(plan),
                         ("code_inspect", "code_edit", "code_verify", "code_review",
                          "commit_prepare"))
        self.assertEqual(plan.steps[1].depends_on, ("inspect",))
        self.assertEqual(plan.steps[4].depends_on, ("review",))

    def test_a_verify_only_request_has_no_edit_role(self):
        plan = plan_for(WorkRequest(objective="check the tests", path="calc.py"))
        self.assertEqual(roster_for(plan), ("code_inspect", "code_verify"))

    def test_a_change_with_no_path_is_refused(self):
        with self.assertRaises(PlanError):
            plan_for(WorkRequest(objective="fix something", change=FIXED))

    def test_a_step_naming_an_unknown_capability_is_refused(self):
        with self.assertRaises(PlanError):
            Step(step_id="x", capability="code_vibe", summary="make it nice")

    def test_two_steps_with_one_id_are_refused(self):
        one = Step(step_id="edit", capability="code_edit", summary="write it")
        with self.assertRaises(PlanError):
            WorkPlan(objective="x", steps=(one, one))

    def test_a_dependency_that_is_not_in_the_plan_is_refused(self):
        step = Step(step_id="edit", capability="code_edit", summary="write it",
                    depends_on=("verify",))
        with self.assertRaises(PlanError):
            WorkPlan(objective="x", steps=(step,))

    def test_the_vocabulary_is_the_teams_own(self):
        # A plan may only name a capability the tree can dispatch. If the team
        # grows a capability, it appears here; if the plan names one it does not
        # have, the run fails at dispatch with a routing error nobody planned for.
        from core.agents.teams.engineering import MANIFEST

        self.assertTrue(set(CAPABILITIES).issubset(set(MANIFEST.capabilities)))


class TestThePlanIsValidatedBeforeItRuns(unittest.TestCase):
    def test_a_cycle_is_refused_when_the_plan_is_built(self):
        one = Step(step_id="a", capability="code_edit", summary="a", depends_on=("b",))
        two = Step(step_id="b", capability="code_edit", summary="b", depends_on=("a",))
        with self.assertRaises(PlanError) as caught:
            WorkPlan(objective="x", steps=(one, two))
        self.assertIn("depends on", str(caught.exception))

    def test_a_dependency_that_runs_after_its_step_is_refused(self):
        first = Step(step_id="edit", capability="code_edit", summary="write")
        second = Step(step_id="verify", capability="code_verify", summary="run",
                      depends_on=("edit",))
        # The same two steps in the wrong order: verify first, then the edit it needs.
        with self.assertRaises(PlanError) as caught:
            WorkPlan(objective="x", steps=(second, first))
        self.assertIn("at or after", str(caught.exception))

    def test_a_missing_dependency_is_refused(self):
        step = Step(step_id="verify", capability="code_verify", summary="run",
                    depends_on=("nothing",))
        with self.assertRaises(PlanError):
            WorkPlan(objective="x", steps=(step,))

    def test_a_runner_refuses_a_plan_built_around_its_validation(self):
        # A plan that never went through the builder - hand-built, or edited after the
        # fact - is still checked by the runner that receives it.
        import dataclasses

        plan = plan_for(WorkRequest(objective="fix add", path="calc.py", change=FIXED))
        # The builder refuses a broken plan, so this one is broken after the fact: the
        # runner has to check the plan it is handed, not the one it hoped for.
        broken = dataclasses.replace(plan)
        object.__setattr__(broken, "steps", (plan.steps[1], plan.steps[0], *plan.steps[2:]))
        root = Path(tempfile.mkdtemp(prefix="workforce-validate-"))
        self.addCleanup(shutil.rmtree, root, True)
        project = build_project(root)
        runner = WorkforceRunner(bridge=object(), project=project)
        with self.assertRaises(ValueError) as caught:
            runner.run(broken)
        self.assertIn("at or after", str(caught.exception))

    def test_a_step_does_not_run_before_its_prerequisite(self):
        # A plan whose edit depends on a verify that has not run: the runner refuses
        # the dependent step rather than running it.
        import dataclasses

        edit = Step(step_id="edit", capability="code_edit", summary="write", path="calc.py",
                    depends_on=("verify",))
        verify = Step(step_id="verify", capability="code_verify", summary="run",
                      depends_on=())
        plan = WorkPlan(objective="x", steps=(verify, edit))
        root = Path(tempfile.mkdtemp(prefix="workforce-deps-"))
        self.addCleanup(shutil.rmtree, root, True)
        project = build_project(root)
        # A body the derivation refuses, so the verify really fails and no repair runs.
        (root / "calc.py").write_text("def add(a, b):\n    total = a - b\n    return total\n",
                                      encoding="utf-8")
        registry = SubAgentRegistry()
        registry.register(EngineeringAgent())
        bridge = SubAgentBridge(registry=registry, runtime=FakeRuntime(), gate=AllowGate())
        runner = WorkforceRunner(bridge=bridge, project=project, budget=RunBudget())
        # The verify fails (the project is broken), so the edit that needs it must not run.
        outcome = runner.run(plan)
        self.assertFalse(outcome.completed)
        self.assertEqual(outcome.stopped_at, "verify")
        self.assertIsNone(outcome.record.state_of("edit"))


class TestTheRecordRefusesUnprovenStates(unittest.TestCase):
    def setUp(self) -> None:
        self.record = WorkRecord(objective="fix add", clock=lambda: 1.0)
        self.edit = Step(step_id="edit", capability="code_edit", summary="write the fix")
        self.verify = Step(step_id="verify", capability="code_verify", summary="run the tests",
                           depends_on=("edit",))
        self.review = Step(step_id="review", capability="code_review", summary="read it back")
        self.commit = Step(step_id="commit", capability="commit_prepare", summary="prepare it")
        for step in (self.edit, self.verify, self.review, self.commit):
            self.record.propose(step)

    def test_a_step_is_proposed_once(self):
        with self.assertRaises(RecordError):
            self.record.advance("edit", "proposed", role="plan", evidence={})

    def test_a_state_cannot_be_skipped(self):
        with self.assertRaises(RecordError) as caught:
            self.record.advance("edit", "tested", role="code_verify",
                                evidence={"command": ["x"], "exit_code": 0, "passed": True})
        self.assertIn("not tested", str(caught.exception))

    def test_a_verify_step_reaches_tested_without_passing_through_written(self):
        # The record describes the work each role did, not a state machine every
        # step is dragged through: a verify step is tested and is never "written".
        self._write()
        self._test()
        self.assertEqual(self.record.state_of("verify"), "tested")
        self.assertEqual(self.record.progression_of("verify"), ("proposed", "tested"))

    def test_a_write_needs_its_digests_and_its_diff(self):
        with self.assertRaises(RecordError) as caught:
            self.record.advance("edit", "written", role="code_edit",
                                evidence={"path": "calc.py"})
        self.assertIn("sha256", str(caught.exception))

    def test_a_test_claim_with_no_run_is_refused(self):
        self._write()
        with self.assertRaises(RecordError) as caught:
            self.record.advance("verify", "tested", role="code_verify", evidence={})
        self.assertIn("command", str(caught.exception))

    def test_a_red_run_is_not_a_tested_step(self):
        self._write()
        with self.assertRaises(RecordError) as caught:
            self.record.advance("verify", "tested", role="code_verify",
                                evidence={"command": ["python3", "-m", "unittest"],
                                          "exit_code": 1, "passed": False})
        self.assertIn("red run is not a tested step", str(caught.exception))

    def test_an_exit_code_that_is_a_boolean_is_refused(self):
        self._write()
        with self.assertRaises(RecordError):
            self.record.advance("verify", "tested", role="code_verify",
                                evidence={"command": ["x"], "exit_code": True, "passed": True})

    def test_a_review_with_nothing_written_behind_it_is_refused(self):
        with self.assertRaises(RecordError) as caught:
            self.record.advance("review", "reviewed", role="code_review",
                                evidence={"path": "calc.py", "sha256": "a" * 64})
        self.assertIn("no write in the record", str(caught.exception))

    def test_a_review_of_another_version_of_the_file_is_refused(self):
        self._write()
        self._test()
        with self.assertRaises(RecordError) as caught:
            self.record.advance("review", "reviewed", role="code_review",
                                evidence={"path": "calc.py", "sha256": "0" * 64})
        self.assertIn("another version", str(caught.exception))

    def test_a_commit_without_a_test_behind_it_is_refused(self):
        self._write()
        with self.assertRaises(RecordError) as caught:
            self.record.advance("commit", "committed", role="commit_prepare",
                                evidence={"commit_id": "a", "message": "m", "patch": "p",
                                          "files": [{"path": "calc.py", "sha256": "a" * 64}]})
        self.assertIn("no tested evidence", str(caught.exception))

    def test_a_commit_after_write_run_and_review_is_allowed(self):
        self._write()
        self._test()
        self.record.advance("review", "reviewed", role="code_review",
                            evidence={"path": "calc.py", "sha256": "a" * 64})
        self.record.advance("commit", "committed", role="commit_prepare",
                            evidence={"commit_id": "a", "message": "m", "patch": "p",
                                      "files": [{"path": "calc.py", "sha256": "a" * 64}]})
        self.assertEqual(self.record.state_of("commit"), "committed")
        self.assertEqual(self.record.holder("commit"), "commit_prepare")

    def test_the_record_is_append_only(self):
        self._write()
        first = [dict(item.as_dict()) for item in self.record.transitions]
        self._test()
        self.assertEqual([dict(item.as_dict()) for item in
                          self.record.transitions[:len(first)]], first)
        self.assertEqual(len(self.record.transitions), len(first) + 1)

    def _write(self) -> None:
        self.record.advance("edit", "written", role="code_edit", evidence={
            "path": "calc.py", "sha256": "a" * 64, "before_sha256": "b" * 64,
            "diff": "--- a/calc.py\n+++ b/calc.py\n"})

    def _test(self) -> None:
        self.record.advance("verify", "tested", role="code_verify", evidence={
            "command": ["python3", "-m", "unittest"], "exit_code": 0, "passed": True,
            "path": "calc.py"})


class TestATwoFileChange(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="workforce-two-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.project = build_two_module_project(self.root)

    def test_the_plan_has_an_edit_and_a_review_per_file_and_one_verify(self):
        plan = plan_for(WorkRequest(objective="fix both", changes=(
            ("calc.py", FIXED), ("stats.py", FIXED_STATS))))
        ids = [step.step_id for step in plan.steps]
        self.assertEqual(ids, ["inspect", "edit-1", "edit-2", "verify", "review-1",
                               "review-2", "commit"])
        self.assertEqual([step.path for step in plan.steps if step.capability == "code_edit"],
                         ["calc.py", "stats.py"])
        # One verify, because a project's tests run against the project: running
        # them once per file would report the same run twice as if it were two.
        self.assertEqual(ids.count("verify"), 1)
        self.assertEqual(plan.steps[3].depends_on, ("edit-1", "edit-2"))

    def test_the_same_file_twice_in_the_change_set_is_refused(self):
        with self.assertRaises(PlanError):
            plan_for(WorkRequest(objective="x", changes=(("calc.py", FIXED),
                                                        ("calc.py", FIXED))))

    def test_a_two_file_change_reaches_one_commit_that_names_both_files(self):
        registry = SubAgentRegistry()
        registry.register(EngineeringAgent())
        bridge = SubAgentBridge(registry=registry, runtime=FakeRuntime(), gate=AllowGate())
        runner = WorkforceRunner(bridge=bridge, project=self.project,
                                 commit_message="fix add and mean")
        outcome = runner.run(plan_for(WorkRequest(objective="fix both", changes=(
            ("calc.py", FIXED), ("stats.py", FIXED_STATS)))))
        self.assertTrue(outcome.completed, outcome.stopped_because)
        record = outcome.record
        for path, expected in (("calc.py", FIXED), ("stats.py", FIXED_STATS)):
            self.assertEqual((self.root / path).read_text(encoding="utf-8"), expected)
            self.assertIsNotNone(record.latest("written", path=path), path)
            self.assertIsNotNone(record.latest("reviewed", path=path), path)
        committed = record.evidence_for("commit", "committed")
        self.assertEqual(sorted(item["path"] for item in committed["files"]),
                         ["calc.py", "stats.py"])
        self.assertIn("stats.py", committed["patch"])
        self.assertIn("calc.py", committed["patch"])


class TestACommitNeedsEveryFileProven(unittest.TestCase):
    def setUp(self) -> None:
        self.record = WorkRecord(objective="two files", clock=lambda: 1.0)
        self.commit = Step(step_id="commit", capability="commit_prepare", summary="prepare it")
        self.record.propose(self.commit)
        for path in ("calc.py", "stats.py"):
            edit = Step(step_id=f"edit:{path}", capability="code_edit", summary="write")
            self.record.propose(edit)
            self.record.advance(edit.step_id, "written", role="code_edit", evidence={
                "path": path, "sha256": "a" * 64, "before_sha256": "b" * 64, "diff": "d"})
        verify = Step(step_id="verify", capability="code_verify", summary="run")
        self.record.propose(verify)
        self.record.advance("verify", "tested", role="code_verify", evidence={
            "command": ["python3", "-m", "unittest"], "exit_code": 0, "passed": True,
            "path": "calc.py", "paths": ["calc.py", "stats.py"]})

    def test_a_file_with_no_review_stops_the_commit(self):
        review = Step(step_id="review:calc.py", capability="code_review", summary="read")
        self.record.propose(review)
        self.record.advance(review.step_id, "reviewed", role="code_review",
                            evidence={"path": "calc.py", "sha256": "a" * 64})
        with self.assertRaises(RecordError) as caught:
            self.record.advance("commit", "committed", role="commit_prepare", evidence={
                "commit_id": "x", "message": "m", "patch": "p",
                "files": [{"path": "calc.py", "sha256": "a" * 64},
                          {"path": "stats.py", "sha256": "a" * 64}]})
        self.assertIn("no reviewed evidence for 'stats.py'", str(caught.exception))

    def test_a_commit_that_names_no_files_is_refused(self):
        with self.assertRaises(RecordError) as caught:
            self.record.advance("commit", "committed", role="commit_prepare", evidence={
                "commit_id": "x", "message": "m", "patch": "p", "files": []})
        self.assertIn("names no files", str(caught.exception))


class TestTheBudgetIsACeiling(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="workforce-budget-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.project = build_project(self.root)

    def runner(self, budget, repair=None, clock=None):
        registry = SubAgentRegistry()
        registry.register(EngineeringAgent())
        bridge = SubAgentBridge(registry=registry, runtime=FakeRuntime(), gate=AllowGate())
        return WorkforceRunner(bridge=bridge, project=self.project, repair=repair,
                               commit_message="fix add", budget=budget,
                               **({"clock": clock} if clock else {}))

    def test_a_step_ceiling_stops_the_run_before_the_step_that_would_exceed_it(self):
        runner = self.runner(RunBudget(max_steps=3))
        outcome = runner.run(plan_for(WorkRequest(objective="fix add", path="calc.py",
                                                  change=FIXED)))
        self.assertFalse(outcome.completed)
        self.assertEqual(outcome.spent["steps"], 3)
        # Three steps ran (inspect, edit, verify); the fourth was named and not run.
        self.assertEqual(outcome.stopped_at, "review")
        self.assertIn("budget is 3 steps", outcome.stopped_because)
        # The step the budget stopped never entered the record as work: it is a
        # refusal naming it, which is the difference between "not done" and
        # "proposed and abandoned".
        self.assertIsNone(outcome.record.state_of("review"))
        self.assertEqual(outcome.record.refusals[-1]["step_id"], "review")
        self.assertFalse((self.root / ".workforce" / "commits").exists())

    def test_a_wall_clock_ceiling_stops_the_run(self):
        ticks = {"now": 0.0}

        def clock():
            ticks["now"] += 120.0
            return ticks["now"]

        runner = self.runner(RunBudget(max_seconds=300.0), clock=clock)
        outcome = runner.run(plan_for(WorkRequest(objective="fix add", path="calc.py",
                                                  change=FIXED)))
        self.assertFalse(outcome.completed)
        self.assertIn("seconds and it has spent", outcome.stopped_because)

    def test_a_repair_ceiling_stops_a_second_repair(self):
        calls = {"n": 0}

        def repair(failure):
            calls["n"] += 1
            return WRONG_FIX

        # The derivation has to refuse for the repair path to be the one under test.
        (self.root / "tests" / "test_calc.py").write_text(
            TEST_FILE.replace("(2, 3), 5", "(2, 3), 7"), encoding="utf-8")

        runner = self.runner(RunBudget(max_repairs=1), repair=repair)
        outcome = runner.run(plan_for(WorkRequest(objective="fix add", path="calc.py",
                                                  change=WRONG_FIX)))
        self.assertFalse(outcome.completed)
        self.assertEqual(calls["n"], 1, "the budget allowed a second repair")
        self.assertIn("still fails", outcome.stopped_because)

    def test_a_test_run_ceiling_is_enforced(self):
        # A repair is available, so without the ceiling the second verify would
        # run: this is the case the ceiling exists for, not the one where the run
        # stops because nobody can name a fix.
        runner = self.runner(RunBudget(max_verify_runs=1), repair=lambda failure: FIXED)
        outcome = runner.run(plan_for(WorkRequest(objective="fix add", path="calc.py",
                                                  change=WRONG_FIX)))
        self.assertFalse(outcome.completed)
        self.assertEqual(outcome.spent["verify_runs"], 1)
        self.assertIn("test runs", outcome.stopped_because)

    def test_the_budget_refuses_a_ceiling_that_would_never_stop_anything(self):
        for bad in ({"max_steps": 0}, {"max_seconds": 0}, {"max_verify_runs": 0},
                    {"max_repairs": -1}):
            with self.assertRaises(ValueError):
                RunBudget(**bad)

    def test_the_outcome_says_what_the_run_spent(self):
        runner = self.runner(RunBudget())
        outcome = runner.run(plan_for(WorkRequest(objective="fix add", path="calc.py",
                                                  change=FIXED)))
        self.assertTrue(outcome.completed, outcome.stopped_because)
        self.assertEqual(outcome.spent["steps"], 5)
        self.assertEqual(outcome.spent["verify_runs"], 1)
        self.assertEqual(outcome.spent["budget"]["max_steps"], 24)


class WorkforceRunTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="workforce-run-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.project = build_project(self.root)

    def runner(self, gate, repair=None, message="fix add"):
        registry = SubAgentRegistry()
        registry.register(EngineeringAgent())
        runtime = FakeRuntime()
        bridge = SubAgentBridge(registry=registry, runtime=runtime, gate=gate)
        return WorkforceRunner(bridge=bridge, project=self.project, repair=repair,
                               commit_message=message), runtime


class TestTheRunHoldsTheEvidenceTogether(WorkforceRunTestCase):
    def test_a_change_that_passes_first_time_reaches_a_prepared_commit(self):
        runner, runtime = self.runner(AllowGate())
        outcome = runner.run(plan_for(WorkRequest(objective="fix add", path="calc.py",
                                                  change=FIXED)))
        self.assertTrue(outcome.completed, outcome.stopped_because)
        record = outcome.record
        self.assertEqual(record.state_of("edit"), "written")
        self.assertEqual(record.state_of("verify"), "tested")
        self.assertEqual(record.state_of("review"), "reviewed")
        self.assertEqual(record.state_of("commit"), "committed")
        self.assertEqual((self.root / "calc.py").read_text(encoding="utf-8"), FIXED)
        self.assertTrue(record.evidence_for("commit", "committed")["commit_id"])
        # The dispatch was audited, by the bridge, where it always was.
        self.assertTrue(any(event == "subagent_completed" for event, _ in runtime.audit.events))

    def test_a_red_run_is_read_and_corrected_and_the_second_run_proves_it(self):
        seen = {}

        def repair(failure):
            # The correction is derived from the failure, so this is never called.
            # If it is, the derivation did not happen and the test says so below.
            seen["called"] = True
            return FIXED

        runner, _ = self.runner(AllowGate(), repair=repair)
        outcome = runner.run(plan_for(WorkRequest(objective="fix add", path="calc.py",
                                                  change=WRONG_FIX)))
        self.assertTrue(outcome.completed, outcome.stopped_because)
        record = outcome.record
        self.assertEqual(record.state_of("repair-1"), "written")
        self.assertEqual(record.state_of("repair-1-verify"), "tested")
        self.assertNotIn("called", seen, "the correction came from the repair, not the failure")
        derived = [item for item in record.refusals if item.get("role") == "derive"]
        self.assertTrue(derived, record.refusals)
        self.assertIn("a + b", derived[0]["reason"])
        self.assertTrue(record.refusals)
        self.assertIn("tests failed", record.refusals[0]["reason"])
        self.assertEqual((self.root / "calc.py").read_text(encoding="utf-8"), FIXED)
        # The steps after the repair ran against the repaired file.
        self.assertEqual(record.state_of("commit"), "committed")

    def test_a_failure_nobody_can_fix_stops_the_run_with_the_failure_in_the_record(self):
        # A test that expects 7 from add(2, 3): no arithmetic combination of the two
        # arguments gives 7, so the derivation refuses and there is no repair here.
        (self.root / "tests" / "test_calc.py").write_text(
            TEST_FILE.replace("(2, 3), 5", "(2, 3), 7"), encoding="utf-8")
        runner, _ = self.runner(AllowGate(), repair=lambda failure: None)
        outcome = runner.run(plan_for(WorkRequest(objective="fix add", path="calc.py",
                                                  change=WRONG_FIX)))
        self.assertFalse(outcome.completed)
        self.assertEqual(outcome.stopped_at, "verify")
        self.assertIn("no fix could be named", outcome.stopped_because)
        self.assertEqual(outcome.record.state_of("commit"), None)
        self.assertFalse((self.root / ".workforce" / "commits").exists())

    def test_a_gated_step_stops_the_run_and_nothing_is_written(self):
        gate = DenyGate()
        runner, runtime = self.runner(gate)
        outcome = runner.run(plan_for(WorkRequest(objective="fix add", path="calc.py",
                                                  change=FIXED)))
        self.assertFalse(outcome.completed)
        # The gate comes first, before even the read: this team's manifest asks for
        # approval for the whole plugin, so the first dispatch is the one that waits.
        self.assertEqual(outcome.stopped_at, "inspect")
        self.assertIn("owner has not approved", outcome.stopped_because)
        self.assertTrue(gate.asked)  # the gate was consulted, not bypassed
        self.assertEqual((self.root / "calc.py").read_text(encoding="utf-8"), BROKEN)
        self.assertTrue(any(event == "subagent_approval_required"
                            for event, _ in runtime.audit.events))

    def test_the_record_says_which_role_held_which_step(self):
        runner, _ = self.runner(AllowGate())
        outcome = runner.run(plan_for(WorkRequest(objective="fix add", path="calc.py",
                                                  change=FIXED)))
        held = {line["step_id"]: line["held_by"] for line in outcome.record.summary()}
        self.assertEqual(held["edit"], "code_edit")
        self.assertEqual(held["verify"], "code_verify")
        self.assertEqual(held["commit"], "commit_prepare")

    def test_the_prepared_commit_is_stored_inside_the_project(self):
        runner, _ = self.runner(AllowGate())
        outcome = runner.run(plan_for(WorkRequest(objective="fix add", path="calc.py",
                                                  change=FIXED)))
        commit_id = outcome.record.evidence_for("commit", "committed")["commit_id"]
        stored = self.root / ".workforce" / "commits" / f"{commit_id[:12]}.md"
        self.assertTrue(stored.is_file(), stored)
        text = stored.read_text(encoding="utf-8")
        self.assertIn("fix add", text)
        self.assertIn("calc.py", text)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
