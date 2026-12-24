"""The documents' numbers are produced, not typed, and this fails when they drift.

The branch shipped stale figures three times, always the same way: a number was typed
into prose, the suite changed, and the disagreement was found by a reviewer instead of
by the build. `scripts/phase1_numbers.py` derives every figure from the tests and from
git; this test runs its check, so a document that contradicts the code fails CI.

The check itself was reviewed and had three holes, each proved closed by a mutation
below: a count spelled in words was invisible, only one sentence's commit count was
compared with git, and the commit list had to contain the sha of the commit carrying
it - so it passed in a shallow clone and failed on a full one.
"""

from __future__ import annotations

import importlib.util
import re
import subprocess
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


def _check(numbers, report_text=None):
    """Run the check with its complaints collected instead of printed."""
    problems = []
    original = print
    try:
        numbers.print = problems.append  # type: ignore[attr-defined]
        code = numbers.check(report_text=report_text)
    finally:
        numbers.print = original  # type: ignore[attr-defined]
    return code, "\n".join(problems)


class TestTheDocumentsAgreeWithTheCode(unittest.TestCase):
    def test_every_stated_number_matches_the_suite_and_git(self):
        """The documents agree - and a mutated copy of them does not.

        The mutations are the three defects review found in this check. Each one was
        live: the report could say "thirty-two native checks" beside a suite of 33, the
        header could claim a commit count nothing compared, and the generated list
        could be accepted only in a clone that could not see the branch.
        """
        numbers = _numbers_module()
        code, output = _check(numbers)
        self.assertEqual(code, 0, output)

        report = (ROOT / "sovereign-twin-phase1-report.md").read_text(encoding="utf-8")

        def refuse(mutated: str, expected: str) -> None:
            self.assertNotEqual(mutated, report)
            code, output = _check(numbers, report_text=mutated)
            self.assertEqual(code, 1, f"the check accepted a document it should refuse: "
                                      f"{expected}")
            self.assertIn(expected, output)

        with self.subTest(mutation="native count spelled in words"):
            self.assertIn("37 native checks", report)
            refuse(report.replace("37 native checks", "thirty-seven native checks", 1),
                   "count in words")

        with self.subTest(mutation="every activation method called a real-Enter scenario"):
            refuse(report.replace("14 activation methods of which 10 deliver Enter",
                                  "14 activation methods of which 14 deliver Enter", 1),
                   "deliver Enter")

        with self.subTest(mutation="one activation method fewer"):
            refuse(report.replace("14 activation methods of which 10 deliver Enter",
                                  "13 activation methods of which 10 deliver Enter", 1),
                   "activation methods")

        with self.subTest(mutation="a window check dropped from the breakdown"):
            refuse(report.replace("15 against native windows and dialogs",
                                  "14 against native windows and dialogs", 1),
                   "against native windows")

        with self.subTest(mutation="a number word with the noun separated"):
            refuse(report.replace("37 checks:", "thirty-seven checks:", 1), "count in words")

        with self.subTest(mutation="a quantity word: a dozen"):
            refuse(report.replace("37 checks:", "a dozen checks:", 1), "count in words")

        with self.subTest(mutation="a quantity word: half"):
            refuse(report.replace("37 native checks", "half the native checks", 1),
                   "count in words")

        with self.subTest(mutation="header count that disagrees with git"):
            refuse(re.sub(r"\d+ commits on top of the Phase 0 tip",
                          "56 commits on top of the Phase 0 tip", report, count=1),
                   "56 commits")

        with self.subTest(mutation="commit count spelled in words"):
            refuse(re.sub(r"\d+ commits on this branch, this one included",
                          "Seventy-one commits on this branch, this one included",
                          report, count=1),
                   "count in words")

        with self.subTest(mutation="a 'gets N' line that disagrees with the count"):
            if numbers.numbers()["commits"] is None:
                # A shallow CI checkout cannot count the branch, so the guard skips this
                # comparison there by design; the mutation cannot be refused by a check
                # that is not looking.
                self.skipTest("this checkout cannot count the branch's commits")
            refuse(re.sub(r"on this branch gets \d+\.", "on this branch gets 5.", report,
                          count=1), "real count at the commit that carries")

        with self.subTest(mutation="header count in a checkout that cannot see the branch"):
            # CI checks out shallow, so the header is compared with the list's own
            # sentence there rather than with git. That comparison must still refuse.
            mutated = re.sub(r"\d+ commits on top of the Phase 0 tip",
                             "56 commits on top of the Phase 0 tip", report, count=1)
            real_commits, real_list = numbers.commits, numbers.commit_list
            numbers.commits = lambda: None
            numbers.commit_list = lambda: None
            try:
                code, output = _check(numbers, report_text=mutated)
            finally:
                numbers.commits, numbers.commit_list = real_commits, real_list
            self.assertEqual(code, 1, "a shallow checkout accepted a wrong header count")
            self.assertIn("but the list's own sentence says", output)

        with self.subTest(mutation="commit count that disagrees with git"):
            if numbers.numbers()["commits"] is None:
                self.skipTest("this checkout cannot count the branch's commits")
            refuse(re.sub(r"\d+ commits on this branch, this one included",
                          "5 commits on this branch, this one included", report, count=1),
                   "but the real count at the commit that carries it is")

        with self.subTest(mutation="a commit list that is not the branch log"):
            listing = numbers.commit_list()
            if listing is None:
                self.skipTest("this checkout cannot see the branch's base commit")
            self.assertGreater(len(listing), 1)
            head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                                  capture_output=True, text=True).stdout.strip()
            self.assertEqual(listing[0].split(" ")[0], head,
                             "a write lists the commit it is written on: the commit that "
                             "carries the document does not exist yet")
            dropped = listing[0].split(" ")[0]
            refuse(report.replace(dropped + " ", "0000000 ", 1),
                   "commit list is not the branch's log")

    def test_a_second_numbers_commit_on_top_is_caught(self):
        """The case that broke: two numbers commits in a row left the count one short.

        The first write produced a list that stopped at the commit it was written on, the
        second numbers commit landed on top, and the report kept a count and a list that
        were both one commit behind the branch. The check has to say so on a clean tree
        rather than accept a count that only looks right while the file is dirty.
        """
        numbers = _numbers_module()
        real = numbers.commits()
        if real is None:
            self.skipTest("this checkout cannot count the branch's commits")
        report = (ROOT / "sovereign-twin-phase1-report.md").read_text(encoding="utf-8")
        problems = []
        original = print
        numbers.print = problems.append
        try:
            # Two numbers commits on top of the one that carried this report: the count
            # in the document now names a commit two behind the tip.
            code = numbers.check(report_text=report, commit_count=real + 2)
        finally:
            numbers.print = original
        output = "\n".join(problems)
        self.assertEqual(code, 1, "a report two commits behind the branch was accepted")
        self.assertIn("real count at the commit that carries it is", output)

        # And the list: the artifact that actually shipped stopped one sha short of the
        # branch, which the list comparison is what catches.
        listing = numbers.commits_before_tip()
        if listing:
            shortest = re.sub(r"^" + re.escape(listing[-1].split(" ")[0]) + r" .*\n", "",
                              report, count=1, flags=re.M)
            problems = []
            numbers.print = problems.append
            try:
                code = numbers.check(report_text=shortest)
            finally:
                numbers.print = original
            self.assertEqual(code, 1, "a list one sha short of the branch was accepted")
            self.assertIn("commit list is not the branch's log", "\n".join(problems))

    def test_the_script_counts_what_it_claims(self):
        numbers = _numbers_module()
        data = numbers.numbers()
        self.assertGreater(data["tests"], 2000)
        # The native count is the three classes that need a desktop, not every test
        # in the module: the comparison tests in that file run everywhere.
        self.assertEqual(data["native"], 37)
        self.assertLessEqual(data["native"],
                             data["per_module"]["test_phase1_uia_windows.py"])
        # Three figures that used to be one: the activation class has methods, some of
        # them deliver Enter, and a method that presses no key is not a real-Enter
        # scenario. Asserting the relations keeps the meanings apart.
        self.assertEqual(data["activation_methods"],
                         data["per_class"]["TestRealEnterActivation"])
        self.assertLess(data["enter_scenarios"], data["activation_methods"],
                        "some activation methods press no key; that is the distinction "
                        "the documents have to keep")
        self.assertEqual(data["enter_scenarios"], data["enter_deliveries"],
                         "each real-Enter scenario should deliver exactly once")
        self.assertGreaterEqual(data["enter_scenarios"], 7)
        self.assertEqual(data["tab_scenarios"], 1)
        self.assertEqual(data["tab_deliveries"], 1)
        # None means this checkout cannot see the base commit (a shallow CI clone);
        # the check reports that rather than pretending the branch is empty.
        if data["commits"] is not None:
            self.assertGreaterEqual(data["commits"], 60)
