"""Reading a failure down to a file and a line, and refusing a fix for another file.

The runs here are real: a real project, a real failing test, a real traceback from a
real process. A diagnosis tested against a traceback typed by hand would prove that
the parser matches the author's idea of unittest's output, not unittest's output.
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
from core.workforce.diagnose import diagnose, diagnose_run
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
    def __init__(self) -> None:
        self.events = []

    def append(self, event: str, **fields) -> None:
        self.events.append((event, fields))


class FakeRuntime:
    """A runtime with a log to write to: a gated dispatch is a critical record."""

    def __init__(self) -> None:
        self.audit = FakeAudit()
        self.redactor = None


def build(root: Path) -> Project:
    (root / "tests").mkdir(parents=True, exist_ok=True)
    (root / "calc.py").write_text(BROKEN, encoding="utf-8")
    (root / "tests" / "__init__.py").write_text("", encoding="utf-8")
    (root / "tests" / "test_calc.py").write_text(TEST_FILE, encoding="utf-8")
    command = [sys.executable, "-m", "unittest", "-q", "tests.test_calc"]
    (root / ".workforce.json").write_text(json.dumps({"test_command": command}),
                                         encoding="utf-8")
    return Project.open(root, command)


#: A body that is not one return expression: the derivation refuses it by design, so
#: these tests exercise the caller's repair path rather than the derived one.
TWO_STATEMENT_BODY = """def add(a, b):
    total = a - b
    return total
"""


class DiagnosisTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="workforce-diag-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.project = build(self.root)

    def failing_run(self):
        return run_command_sync(self.project).as_dict()


class TestARealFailureIsLocated(DiagnosisTestCase):
    def test_the_failing_line_and_the_definition_are_both_named(self):
        diagnosis = diagnose_run(self.failing_run(), self.project,
                                 code_map=CodeMap.build(self.root))
        self.assertTrue(diagnosis.located)
        self.assertEqual(diagnosis.failed_test, "tests.test_calc.TestAdd.test_adds")
        # The assertion is in the test; the defect is in what the assertion called.
        self.assertEqual(diagnosis.file, "tests/test_calc.py")
        self.assertEqual(diagnosis.symbol, "add")
        self.assertEqual(diagnosis.definition_file, "calc.py")
        self.assertEqual(diagnosis.definition_line, 1)
        self.assertEqual(diagnosis.blame_file, "calc.py")

    def test_the_test_id_is_read_the_same_way_on_both_python_spellings(self):
        # 3.10 prints the class, 3.11 prints class and method. Both lines are real
        # output from a run of the same test; neither may name the test twice.
        for line in ("FAIL: test_adds (tests.test_calc.TestAdd)",
                     "FAIL: test_adds (tests.test_calc.TestAdd.test_adds)"):
            output = ("Traceback (most recent call last):\n"
                      '  File "' + str(self.root / "tests" / "test_calc.py") + '", line 7, '
                      "in test_adds\n"
                      "    self.assertEqual(add(2, 3), 5)\n"
                      "AssertionError: -1 != 5\n" + line + "\n")
            diagnosis = diagnose(output, self.project)
            self.assertEqual(diagnosis.failed_test, "tests.test_calc.TestAdd.test_adds", line)

    def test_the_assertion_s_two_values_are_read(self):
        diagnosis = diagnose_run(self.failing_run(), self.project)
        self.assertEqual(diagnosis.error_kind, "AssertionError")
        # unittest prints "first != second" for assertEqual(first, second): the left
        # side is what the code produced, the right side is what the test expected.
        self.assertEqual(diagnosis.actual, "-1")
        self.assertEqual(diagnosis.expected, "5")

    def test_the_source_line_is_read_from_the_file_not_the_log(self):
        diagnosis = diagnose_run(self.failing_run(), self.project)
        self.assertIn("assertEqual(add(2, 3), 5)", diagnosis.source_line)

    def test_the_summary_says_where_without_inventing_anything(self):
        diagnosis = diagnose_run(self.failing_run(), self.project)
        self.assertIn("tests/test_calc.py:7", diagnosis.summary())
        self.assertIn("-1 != 5", diagnosis.summary())


class TestItRefusesRatherThanGuesses(DiagnosisTestCase):
    def test_an_empty_run_says_there_is_nothing_to_read(self):
        diagnosis = diagnose_run({"stdout": "", "stderr": ""}, self.project)
        self.assertFalse(diagnosis.located)
        self.assertIn("printed nothing", diagnosis.reason)

    def test_a_killed_run_is_not_a_line_of_code(self):
        diagnosis = diagnose_run({"stdout": "", "stderr": "killed after 1s timeout",
                                  "timed_out": True}, self.project)
        self.assertFalse(diagnosis.located)
        self.assertIn("killed", diagnosis.reason)

    def test_a_traceback_with_no_project_frame_is_not_this_project_s_defect(self):
        output = ('Traceback (most recent call last):\n'
                  '  File "/usr/lib/python3.10/json/decoder.py", line 355, in raw_decode\n'
                  '    obj, end = self.scan_once(s, idx)\n'
                  'json.decoder.JSONDecodeError: Expecting value\n')
        diagnosis = diagnose(output, self.project)
        self.assertFalse(diagnosis.located)
        self.assertIn("outside the project", diagnosis.reason)

    def test_a_run_with_no_traceback_is_reported_as_such(self):
        diagnosis = diagnose("OK (skipped=1)\n", self.project)
        self.assertFalse(diagnosis.located)
        self.assertIn("no traceback", diagnosis.reason)


class TestTheRunnerUsesTheDiagnosis(DiagnosisTestCase):
    def runner(self, repair):
        registry = SubAgentRegistry()
        registry.register(EngineeringAgent())
        bridge = SubAgentBridge(registry=registry, runtime=FakeRuntime(), gate=AllowGate())
        return WorkforceRunner(bridge=bridge, project=self.project, repair=repair,
                               commit_message="fix add", budget=RunBudget())

    def test_the_repair_is_handed_the_file_and_line_not_the_raw_log(self):
        seen = {}

        def repair(failure):
            seen["diagnosis"] = failure["diagnosis"]
            return FIXED

        # This test is about what the repair is handed, so the body has to be one the
        # derivation refuses: two statements, not one return expression.
        outcome = self.runner(repair).run(plan_for(WorkRequest(
            objective="fix add", path="calc.py", change=TWO_STATEMENT_BODY)))
        self.assertTrue(outcome.completed, outcome.stopped_because)
        diagnosis = seen["diagnosis"]
        self.assertEqual(diagnosis["definition_file"], "calc.py")
        self.assertEqual(diagnosis["definition_line"], 1)
        self.assertEqual(diagnosis["symbol"], "add")
        # The body is "total = a - b; return total", so the value the code produced is
        # -1 and the value the test expects is 5.
        self.assertEqual(diagnosis["expected"], "5")
        self.assertEqual(diagnosis["actual"], "-1")

    def test_a_fix_for_a_different_file_than_the_failure_points_at_is_refused(self):
        def repair(failure):
            return ("tests/test_calc.py", TEST_FILE.replace("(2, 3), 5", "(2, 3), 6"))

        outcome = self.runner(repair).run(plan_for(WorkRequest(
            objective="fix add", path="calc.py", change=TWO_STATEMENT_BODY)))
        self.assertFalse(outcome.completed)
        self.assertIn("not a fix for this failure", outcome.stopped_because)
        self.assertIn("calc.py", outcome.stopped_because)
        self.assertIn("tests/test_calc.py", outcome.stopped_because)
        # The test file is untouched: a refused correction writes nothing.
        self.assertEqual((self.root / "tests" / "test_calc.py").read_text(encoding="utf-8"),
                         TEST_FILE)

    def test_the_record_carries_what_the_failure_was_read_as(self):
        outcome = self.runner(lambda failure: None).run(plan_for(WorkRequest(
            objective="fix add", path="calc.py", change=TWO_STATEMENT_BODY)))
        self.assertFalse(outcome.completed)
        read = [item for item in outcome.record.refusals if item.get("role") == "diagnosis"]
        self.assertTrue(read, outcome.record.refusals)
        self.assertEqual(read[0]["evidence"]["definition_file"], "calc.py")
        self.assertIn("the failure was read", read[0]["reason"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
