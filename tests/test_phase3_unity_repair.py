"""The repair loop: bounded, evidenced, and unable to cheat."""
import shutil
import tempfile
import unittest
from pathlib import Path

from core.unity import repair as repair_module
from core.unity.objective import Objective, apply, plan
from core.unity.project import inspect_project
from core.unity.provenance import failed, verified

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "unity-mini"


class FakeRun:
    def __init__(self, ok, reason=""):
        self.ok = ok
        self.reason = reason

    def fact(self, detail=""):
        if self.ok:
            return verified({"total": 2, "passed": 2}, detail=detail or "2 of 2 passed")
        return failed(self.reason or "1 test(s) failed", value={"failed": 1})


class TestTheRepairLoop(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.root = Path(self.tmp) / "project"
        shutil.copytree(FIXTURE, self.root)
        self.project = inspect_project(self.root)
        edits, _ = plan(self.project, Objective("speed", "PlayerController.speed", "9"))
        apply(self.project, edits)
        self.edit = edits[0]

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_a_failing_change_is_corrected_and_the_original_failure_is_kept(self):
        original = failed("1 test(s) failed: TheDefaultSpeedIsFive")
        outcome = repair_module.repair(
            original_failure=original,
            candidates=[("restore the speed the project asserts",
                         repair_module.revert_edit(self.project, self.edit))],
            test_runner=lambda: {"run": FakeRun(True)},
            paths=[self.edit.path])
        self.assertTrue(outcome.corrected)
        self.assertEqual(outcome.original_failure.detail, original.detail,
                         "the failure evidence is kept, not replaced by the fix")
        self.assertEqual(len(outcome.attempts), 1)
        self.assertTrue(outcome.attempts[0].ok)
        text = (self.root / self.edit.path).read_text(encoding="utf-8")
        self.assertIn("speed: 5", text, "the field is back to what the project asserted")

    def test_the_attempts_are_bounded(self):
        calls = []

        def runner():
            calls.append(1)
            return {"run": FakeRun(False)}

        outcome = repair_module.repair(
            original_failure=failed("still red"),
            candidates=[("first", lambda: failed("could not apply")),
                        ("second", lambda: failed("could not apply")),
                        ("third", lambda: failed("could not apply"))],
            test_runner=runner, max_attempts=2)
        self.assertFalse(outcome.corrected)
        self.assertEqual(len(outcome.attempts), 2, "two attempts, not three")
        self.assertEqual(calls, [], "a correction that never applied is not re-run")

    def test_editing_a_test_is_refused_before_anything_is_written(self):
        with self.assertRaises(repair_module.RefusedCorrection) as caught:
            repair_module.repair(
                original_failure=failed("red"),
                candidates=[("weaken the assertion", lambda: failed("no"))],
                test_runner=lambda: {"run": FakeRun(True)},
                paths=["Assets/Tests/EditMode/PlayerControllerTests.cs"])
        self.assertIn("may not edit", str(caught.exception))

    def test_an_unresolved_repair_says_so_and_carries_every_attempt(self):
        outcome = repair_module.repair(
            original_failure=failed("red"),
            candidates=[("try a", lambda: failed("a could not apply")),
                        ("try b", lambda: failed("b could not apply"))],
            test_runner=lambda: {"run": FakeRun(False)})
        self.assertTrue(outcome.unresolved)
        payload = outcome.as_dict()
        self.assertFalse(payload["corrected"])
        self.assertEqual(len(payload["attempts"]), 2)
        self.assertIn("red", payload["original_failure"]["detail"])


if __name__ == "__main__":
    unittest.main()
