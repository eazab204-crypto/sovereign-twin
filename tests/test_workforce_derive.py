"""Deriving a correction from the failure, and refusing when it cannot be derived.

The class this covers is narrow and stated: an assertion comparing a call to an
expected value, and a function whose body is a single return expression. Every test
below is either that class working or that class being refused for a reason it prints.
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
from core.code_map import CodeMap
from core.workforce.command import run_command_sync
from core.workforce.derive import DerivationError, derive_correction
from core.workforce.diagnose import diagnose_run
from core.workforce.plan import WorkRequest, plan_for
from core.workforce.project import Project
from core.workforce.runner import RunBudget, WorkforceRunner

BROKEN = "def add(a, b):\n    return a - b\n"
FIXED = "def add(a, b):\n    return a + b\n"
TWO_STATEMENTS = "def add(a, b):\n    total = a - b\n    return total\n"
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


def build(root: Path, *, module: str = BROKEN, assertion: str = "self.assertEqual(add(2, 3), 5)",
          arguments: str = "2, 3") -> Project:
    (root / "tests").mkdir(parents=True, exist_ok=True)
    (root / "calc.py").write_text(module, encoding="utf-8")
    (root / "tests" / "__init__.py").write_text("", encoding="utf-8")
    (root / "tests" / "test_calc.py").write_text(
        TEST_FILE.replace("self.assertEqual(add(2, 3), 5)", assertion), encoding="utf-8")
    command = [sys.executable, "-m", "unittest", "-q", "tests.test_calc"]
    (root / ".workforce.json").write_text(json.dumps({"test_command": command}),
                                         encoding="utf-8")
    return Project.open(root, command)


class DerivationTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="workforce-derive-"))
        self.addCleanup(shutil.rmtree, self.root, True)

    def diagnosis_for(self, project: Project):
        run = run_command_sync(project).as_dict()
        return diagnose_run(run, project, code_map=CodeMap.build(self.root)).as_dict()


class TestItDerivesTheCorrection(DerivationTestCase):
    def test_the_expression_is_derived_from_the_values_the_failure_reported(self):
        project = build(self.root)
        correction = derive_correction(project, self.diagnosis_for(project))
        self.assertEqual(correction.expression, "a + b")
        self.assertEqual(correction.path, "calc.py")
        self.assertEqual(correction.arguments, (2, 3))
        self.assertEqual(correction.expected, 5)
        self.assertEqual(correction.actual, -1)
        # The file's own line endings are preserved, and on Windows the source that was
        # read has CRLF, so the corrected text keeps them. The bytes on disk are what
        # matter, not which newline the platform prefers.
        self.assertEqual(correction.content.replace("\r\n", "\n"), FIXED)

    def test_the_corrected_project_passes(self):
        project = build(self.root)
        correction = derive_correction(project, self.diagnosis_for(project))
        project.write_text("calc.py", correction.content)
        self.assertTrue(run_command_sync(project).passed)

    def test_a_different_defect_yields_a_different_expression(self):
        project = build(self.root, module="def add(a, b):\n    return a + b\n",
                        assertion="self.assertEqual(add(2, 3), 6)")
        correction = derive_correction(project, self.diagnosis_for(project))
        self.assertEqual(correction.expression, "a * b")


class TestItRefusesWhenItCannotDerive(DerivationTestCase):
    def test_a_body_that_is_not_one_return_expression_is_refused(self):
        project = build(self.root, module=TWO_STATEMENTS)
        with self.assertRaises(DerivationError) as caught:
            derive_correction(project, self.diagnosis_for(project))
        self.assertIn("exactly one return", str(caught.exception))

    def test_an_argument_that_is_not_a_literal_is_refused(self):
        project = build(self.root, assertion="self.assertEqual(add(len([1, 2]), 3), 5)")
        with self.assertRaises(DerivationError) as caught:
            derive_correction(project, self.diagnosis_for(project))
        self.assertIn("not a literal", str(caught.exception))

    def test_an_expected_value_no_candidate_reaches_is_refused(self):
        project = build(self.root, assertion="self.assertEqual(add(2, 3), 7)")
        with self.assertRaises(DerivationError) as caught:
            derive_correction(project, self.diagnosis_for(project))
        self.assertIn("none of the", str(caught.exception))
        self.assertIn("7", str(caught.exception))

    def test_two_candidates_that_both_fit_are_refused_rather_than_guessed(self):
        # 1 and 1: a*b, a/b, a//b and a**b all produce 1, so the correction is not
        # determined by this failure and none is applied.
        project = build(self.root, assertion="self.assertEqual(add(1, 1), 1)")
        with self.assertRaises(DerivationError) as caught:
            derive_correction(project, self.diagnosis_for(project))
        self.assertIn("not determined", str(caught.exception))

    def test_a_failure_with_no_expected_value_is_refused(self):
        project = build(self.root)
        diagnosis = self.diagnosis_for(project)
        diagnosis["expected"] = ""
        with self.assertRaises(DerivationError):
            derive_correction(project, diagnosis)

    def test_a_failure_with_no_resolved_symbol_is_refused(self):
        project = build(self.root)
        diagnosis = self.diagnosis_for(project)
        diagnosis["symbol"] = ""
        with self.assertRaises(DerivationError) as caught:
            derive_correction(project, diagnosis)
        self.assertIn("names no function", str(caught.exception))


class TestArithmeticCannotEscape(DerivationTestCase):
    def test_a_division_by_zero_among_the_candidates_does_not_escape(self):
        from core.workforce.derive import _evaluate

        with self.assertRaises(DerivationError) as caught:
            _evaluate("a / b", {"a": 1, "b": 0})
        self.assertIn("divides by zero", str(caught.exception))
        with self.assertRaises(DerivationError):
            _evaluate("a % b", {"a": 1, "b": 0})
        with self.assertRaises(DerivationError):
            _evaluate("a // b", {"a": 1, "b": 0})

    def test_a_division_by_zero_in_one_candidate_does_not_stop_the_loop(self):
        # Walking the candidates for arguments that include a zero: the dividing ones
        # raise a controlled DerivationError and the rest are evaluated. Nothing
        # escapes as a ZeroDivisionError.
        from core.workforce.derive import _candidates, _evaluate

        env = {"a": 1, "b": 0}
        refused, evaluated = 0, 0
        for candidate in _candidates(["a", "b"]):
            try:
                _evaluate(candidate, env)
                evaluated += 1
            except DerivationError:
                refused += 1
        self.assertGreaterEqual(refused, 3, "the dividing candidates were not refused")
        self.assertGreater(evaluated, 0)

    def test_an_exponent_past_the_bound_is_refused(self):
        from core.workforce.derive import _evaluate

        with self.assertRaises(DerivationError) as caught:
            _evaluate("a ** b", {"a": 2, "b": 9999})
        self.assertIn("past the", str(caught.exception))

    def test_an_exponent_within_the_bound_still_works(self):
        from core.workforce.derive import _evaluate

        self.assertEqual(_evaluate("a ** b", {"a": 2, "b": 10}), 1024)

    def test_an_enormous_result_is_refused_rather_than_kept(self):
        from core.workforce.derive import _bounded

        with self.assertRaises(DerivationError) as caught:
            _bounded(10 ** 5000)
        self.assertIn("digits", str(caught.exception))
        # A number a function could plausibly return is kept.
        self.assertEqual(_bounded(10 ** 100), 10 ** 100)

    def test_a_valid_calculation_still_derives(self):
        project = build(self.root, assertion="self.assertEqual(add(2, 3), 8)")
        correction = derive_correction(project, self.diagnosis_for(project))
        self.assertEqual(correction.expression, "a ** b")


class TestTheRunDerivesItWithoutHelp(DerivationTestCase):
    def test_a_run_with_no_repair_callable_still_corrects_the_defect(self):
        project = build(self.root)
        registry = SubAgentRegistry()
        registry.register(EngineeringAgent())
        bridge = SubAgentBridge(registry=registry, runtime=FakeRuntime(), gate=AllowGate())
        runner = WorkforceRunner(bridge=bridge, project=project, commit_message="fix add",
                                 budget=RunBudget(), repair=None)
        outcome = runner.run(plan_for(WorkRequest(
            objective="fix add", path="calc.py",
            change="def add(a, b):\n    return a * b\n")))
        self.assertTrue(outcome.completed, outcome.stopped_because)
        self.assertEqual((self.root / "calc.py").read_text(encoding="utf-8"), FIXED)
        derived = [item for item in outcome.record.refusals if item.get("role") == "derive"]
        self.assertTrue(derived)
        self.assertIn("a + b", derived[0]["reason"])
        self.assertTrue(derived[0]["evidence"]["derived"])
        self.assertEqual(derived[0]["evidence"]["expected"], 5)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
