"""The documents' numbers are produced, not typed, and this fails when they drift.

The branch shipped stale figures three times, always the same way: a number was typed
into prose, the suite changed, and the disagreement was found by a reviewer instead of
by the build. `scripts/phase1_numbers.py` derives every figure from the tests and from
git; this test runs its check, so a document that contradicts the code fails CI.
"""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _numbers_module():
    path = ROOT / "scripts" / "phase1_numbers.py"
    spec = importlib.util.spec_from_file_location("phase1_numbers", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class TestTheDocumentsAgreeWithTheCode(unittest.TestCase):
    def test_every_stated_number_matches_the_suite_and_git(self):
        numbers = _numbers_module()
        problems = []

        def collect(problem: str) -> None:
            problems.append(problem)

        original = print
        try:
            numbers.print = collect  # type: ignore[attr-defined]
            code = numbers.check()
        finally:
            numbers.print = original  # type: ignore[attr-defined]
        self.assertEqual(code, 0, "\n".join(problems))

    def test_the_script_counts_what_it_claims(self):
        numbers = _numbers_module()
        data = numbers.numbers()
        self.assertGreater(data["tests"], 2000)
        # The native count is the three classes that need a desktop, not every test
        # in the module: the comparison tests in that file run everywhere.
        self.assertEqual(data["native"], 32)
        self.assertLessEqual(data["native"],
                             data["per_module"]["test_phase1_uia_windows.py"])
        self.assertGreaterEqual(data["enter_scenarios"], 8)
        # None means this checkout cannot see the base commit (a shallow CI clone);
        # the check reports that rather than pretending the branch is empty.
        if data["commits"] is not None:
            self.assertGreaterEqual(data["commits"], 60)
