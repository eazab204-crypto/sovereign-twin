"""The end-to-end flow: that each step carries evidence, and that a gap is named."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from core.unity import objective as flow
from core.unity.project import inspect_project

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "unity-mini"

OBJECTIVE = flow.Objective("raise the default speed to 9", "PlayerController.speed", "9")


class FakeOperation:
    def __init__(self, payload):
        self.result = payload


class FakeResult:
    def __init__(self, payload, status="ok"):
        self.status = status
        self.operations = [FakeOperation(payload)]


class TestTheFlow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.root = Path(self.tmp) / "project"
        shutil.copytree(FIXTURE, self.root)
        self.project = inspect_project(self.root)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def editor_reading(self, value):
        def call(operation, parameters):
            return FakeResult({"path": parameters.get("prefab", ""),
                               "objects": [{"name": "Player", "components": [
                                   {"type": "PlayerController", "properties": {"speed": value}}]}]})
        return call

    def test_the_plan_names_the_file_the_field_and_the_value(self):
        edits, fact = flow.plan(self.project, OBJECTIVE)
        self.assertTrue(edits, "the fixture's PlayerController has a serialized speed")
        self.assertEqual(fact.provenance, "inspected")
        self.assertTrue(any(edit.field == "speed" and edit.after == "9" for edit in edits))

    def test_a_field_that_is_not_there_is_a_failure_that_names_it(self):
        edits, fact = flow.plan(self.project, flow.Objective("x", "PlayerController.jump", "3"))
        self.assertEqual(edits, [])
        self.assertEqual(fact.provenance, "failed-to-inspect")
        self.assertIn("jump", fact.detail)

    def test_the_change_reports_the_diff_it_wrote(self):
        edits, _ = flow.plan(self.project, OBJECTIVE)
        written, fact, diff = flow.apply(self.project, edits)
        self.assertEqual(fact.provenance, "inspected")
        self.assertIn("+  speed: 9", diff.replace("\n", "\n"), "the diff shows the new value")
        text = (self.root / written[0].path).read_text(encoding="utf-8")
        self.assertIn("speed: 9", text)

    def test_the_editor_proves_the_change_only_when_it_reads_the_new_value(self):
        edits, _ = flow.plan(self.project, OBJECTIVE)
        flow.apply(self.project, edits)
        good = flow.verify_in_editor(self.project, OBJECTIVE,
                                     self.editor_reading("9"), "prefab.inspect",
                                     {"prefab": edits[0].path})
        self.assertEqual(good.provenance, "verified-through-unity")
        stale = flow.verify_in_editor(self.project, OBJECTIVE,
                                      self.editor_reading("5"), "prefab.inspect",
                                      {"prefab": edits[0].path})
        self.assertEqual(stale.provenance, "failed-to-inspect")
        self.assertIn("still reads", stale.detail)

    def test_without_an_editor_the_report_names_the_dependency_and_is_not_complete(self):
        report = flow.run(self.project, OBJECTIVE)
        self.assertFalse(report.complete)
        blockers = report.blockers()
        self.assertTrue(any("prove" in blocker and "licensed Editor" in blocker
                            for blocker in blockers))
        self.assertTrue(any("test" in blocker for blocker in blockers))

    def test_a_full_run_is_complete_only_with_both_proofs(self):
        def test_runner():
            return {"run": _Run()}

        report = flow.run(self.project, OBJECTIVE, editor=self.editor_reading("9"),
                          test_runner=test_runner)
        self.assertTrue(report.complete, json.dumps(report.as_dict(), indent=1))
        self.assertEqual(report.step("prove")["provenance"], "verified-through-unity")
        self.assertEqual(report.step("test")["provenance"], "verified-through-unity")


class TestTheRepairObjective(unittest.TestCase):
    """The repair has to work off the plan's own record, not a fresh look at the tree."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.root = Path(self.tmp) / "project"
        shutil.copytree(FIXTURE, self.root)
        self.project = inspect_project(self.root)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_the_change_is_still_in_the_plan_after_it_has_been_written(self):
        class Failing:
            ok = False
            reason = "1 test(s) failed: TheDefaultSpeedIsFive"

            def fact(self, detail=""):
                from core.unity.provenance import failed
                return failed(self.reason, value={"failed": 1})

        report = flow.run(self.project, OBJECTIVE,
                          editor=lambda operation, parameters: FakeResult(
                              {"objects": [{"name": "Player", "components": [
                                  {"type": "PlayerController", "properties": {"speed": "9"}}]}]}),
                          test_runner=lambda: {"run": Failing()})
        planned = report.step("plan")["value"]
        self.assertTrue(planned, "the plan keeps the edit it made, so a repair can undo it")
        self.assertEqual(planned[0]["before"], "5")
        self.assertEqual(planned[0]["after"], "9")
        # A fresh plan would find nothing, which is why the repair reads this record.
        again, _ = flow.plan(self.project, OBJECTIVE)
        self.assertEqual(again, [], "nothing differs any more, so re-planning cannot help")


class TestTheRegressionObjective(unittest.TestCase):
    """The half of the demonstration that matters: a change the tests reject."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.root = Path(self.tmp) / "project"
        shutil.copytree(FIXTURE, self.root)
        self.project = inspect_project(self.root)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_a_failing_test_run_makes_the_report_incomplete(self):
        class FailingRun:
            ok = False
            reason = "1 test(s) failed: TheDefaultSpeedIsFive"

            def fact(self, detail=""):
                from core.unity.provenance import failed
                return failed(self.reason, value={"total": 2, "failed": 1})

        report = flow.run(self.project, OBJECTIVE,
                          editor=lambda operation, parameters: FakeResult(
                              {"objects": [{"name": "Player", "components": [
                                  {"type": "PlayerController",
                                   "properties": {"speed": "9"}}]}]}),
                          test_runner=lambda: {"run": FailingRun()})
        self.assertFalse(report.complete, "a failing test cannot leave the flow complete")
        self.assertIn("TheDefaultSpeedIsFive", report.step("test")["detail"])


class _Run:
    ok = True

    def fact(self, detail=""):
        from core.unity.provenance import verified
        return verified({"total": 2, "passed": 2}, detail=detail or "2 of 2 passed")


if __name__ == "__main__":
    unittest.main()
