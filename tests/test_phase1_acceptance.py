"""The acceptance checks, run where a desktop exists in memory.

This is the same code path the owner runs on his laptop, against the simulated
backend. It proves the checks work and that a failure comes back as one readable
line. It is not evidence about a real desktop, and the skips say so.
"""

from __future__ import annotations

import sys
import os
import tempfile
import unittest
from pathlib import Path

from core.host import acceptance
from core.host.agent import WindowsHostAgent
from core.host.paths import PathPolicy
from core.host.policy import HostPolicy
from core.host.receipts import Status
from core.host.simulated import simulated_host

ON_WINDOWS = sys.platform == "win32"


def _agent(root: Path, *, with_gate: bool = True) -> WindowsHostAgent:
    gate = None
    if with_gate:
        from core.approval import DurableApprovalGate

        gate = DurableApprovalGate(root / "saga.db")
    policy = HostPolicy(path_policy=PathPolicy(roots=[str(root)]), gate=gate)
    return WindowsHostAgent(simulated_host(windows=["Notepad"]), policy,
                            evidence_dir=root / "evidence")


class TestTheInputCheckClosesTheWindowItOpened(unittest.TestCase):
    """The window the input check opened is closed even when the check stops early."""

    class _Agent:
        """A facade that answers like Windows, and records what it was asked."""

        def __init__(self, process_name):
            self.calls = []
            self.process_name = process_name

        def execute(self, operation, parameters=None, *, approval_token=None, **kwargs):
            self.calls.append(operation)
            if operation == "app.launch":
                return {"status": Status.VERIFIED_SUCCESS, "result": {"pid": 4242}}
            if operation == "window.list":
                return {"status": Status.VERIFIED_SUCCESS,
                        "result": {"windows": [{"handle": 77, "rect": {"left": 0, "top": 0}}]}}
            if operation == "window.inspect":
                return {"status": Status.VERIFIED_SUCCESS,
                        "result": {"window": {"process_name": self.process_name},
                                   "controls": []}}
            return {"status": Status.VERIFIED_SUCCESS, "result": {}}

    def test_an_exception_on_the_way_still_closes_the_window(self):
        # The close used to sit on each return path, so anything that raised between
        # the launch and the close left the window on his desktop.
        from core.host import acceptance

        class _Raising(TestTheInputCheckClosesTheWindowItOpened._Agent):
            def execute(self, operation, parameters=None, *, approval_token=None, **kwargs):
                if operation == "window.focus":
                    raise RuntimeError("the desktop went away")
                return super().execute(operation, parameters,
                                       approval_token=approval_token, **kwargs)

        agent = _Raising("notepad.exe")
        results = acceptance.check_input(agent, Path(tempfile.mkdtemp()),
                                        allow_destructive=False)
        self.assertIn("window.close", agent.calls,
                      "an exception left the window the check opened on the desktop")
        self.assertEqual(results[-1].name, "the test window is closed")
        self.assertTrue(any(r.status == acceptance.FAILED and r.name == "the check ran to the end"
                            for r in results), [r.line() for r in results])

    def test_a_window_that_is_not_the_one_opened_is_left_closed(self):
        # The application came back under another process name. The check must not
        # type into it - and must not walk away leaving it open either.
        from core.host import acceptance

        agent = self._Agent("powershell.exe")
        results = acceptance.check_input(agent, Path(tempfile.mkdtemp()),
                                        allow_destructive=False)
        self.assertEqual(results[-1].name, "the test window is closed")
        self.assertIn("window.close", agent.calls,
                      "the check skipped typing and left its own window open")
        self.assertNotIn("text.type", agent.calls)
        self.assertNotIn("key.press", agent.calls)


class TestTheAcceptanceChecksOnASimulatedDesktop(unittest.TestCase):
    """Every capability the brief lists, except the ones a headless runner cannot have."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.agent = _agent(self.root)
        self.addCleanup(lambda: getattr(self.agent.policy.gate, "close", lambda: None)())

    def _run(self, only=None):
        return acceptance.run(self.agent, self.root / "workspace",
                              allow_destructive=True, only=only)

    def test_every_group_passes_on_the_simulated_desktop(self):
        groups = ["1", "2", "3", "4", "6", "7", "8"]
        if ON_WINDOWS:
            groups.append("5")  # the shell checks need a real PowerShell
        results = self._run(only=groups)
        failed = [item for item in results if item.status == acceptance.FAILED]
        self.assertEqual(failed, [], "\n".join(item.line() for item in failed))
        summary = acceptance.summarise(results)
        self.assertTrue(summary["ok"], summary)
        self.assertGreaterEqual(summary["passed"], 20, summary)

        # The total must not depend on what the machine could do. The owner's first real
        # Windows run printed 20 checks where the document said 36, because a group that
        # could not open a window returned after one result and the rest vanished.
        planned = sum(len(names) for names in acceptance.PLANNED.values())
        self.assertEqual(len(self._run()), planned,
                         "a full run has to report every planned check")

        with self.subTest(machine="a window that cannot be opened"):
            real = acceptance._run

            def refusing(agent, operation, parameters, token=None):
                if operation == "app.launch":
                    return {"status": "DENIED",
                            "error": {"message": "notepad.exe is not an absolute path"}}
                return real(agent, operation, parameters, token)

            acceptance._run = refusing
            try:
                broken = self._run()
            finally:
                acceptance._run = real
            self.assertEqual(len(broken), planned,
                             "a group that ends early must still report the checks it "
                             "did not reach")
            self.assertTrue([item for item in broken if item.status == acceptance.SKIPPED],
                            "the checks that were not reached are not reported as skipped")

        with self.subTest(machine="a group that raises"):
            real_commands = acceptance.check_commands

            def broken(agent, workspace, **kwargs):
                raise RuntimeError("the group broke")

            acceptance.check_commands = broken
            try:
                raised = self._run()
            finally:
                acceptance.check_commands = real_commands
            self.assertEqual(len(raised), planned,
                             "a raising group must not add a row of its own: that is "
                             "how the total moved past 36")
            failures = [item for item in raised if item.status == acceptance.FAILED]
            self.assertEqual(len(failures), 1, [item.line() for item in failures])
            self.assertIn("the group broke", failures[0].detail)

        with self.subTest(machine="a PATH that cannot resolve notepad or powershell"):
            from core.host.paths import system_executable

            fake_root = Path(tempfile.mkdtemp())
            (fake_root / "System32").mkdir()
            (fake_root / "System32" / "notepad.exe").write_bytes(b"")
            saved = os.environ.get("SystemRoot")
            os.environ["SystemRoot"] = str(fake_root)
            try:
                self.assertEqual(system_executable("notepad.exe"),
                                 str(fake_root / "System32" / "notepad.exe"),
                                 "a tool under System32 has to be found without PATH")
                self.assertEqual(system_executable("absent.exe"), "absent.exe",
                                 "a tool that is not there is reported by name, not invented")
            finally:
                if saved is None:
                    os.environ.pop("SystemRoot", None)
                else:
                    os.environ["SystemRoot"] = saved

    def test_the_security_group_is_all_refusals_and_every_one_holds(self):
        results = acceptance.run(self.agent, self.root / "workspace",
                                 allow_destructive=False, only=["6"])
        statuses = {item.name: item.status for item in results}
        self.assertTrue(statuses, "the security group produced nothing")
        failed = [item.line() for item in results if item.status == acceptance.FAILED]
        self.assertEqual(failed, [], "\n".join(failed))

    def test_without_the_owners_yes_a_destructive_check_is_skipped_not_passed(self):
        results = acceptance.run(self.agent, self.root / "workspace",
                                 allow_destructive=False, only=["4"])
        deletes = [item for item in results if "deleted" in item.name]
        self.assertTrue(deletes, "there is no delete check to look at")
        self.assertEqual(deletes[0].status, acceptance.SKIPPED, deletes[0].line())
        self.assertIn("approval", deletes[0].detail)

    def test_a_failure_reads_as_one_line_with_the_capability_in_it(self):
        class Broken:
            backend = type("B", (), {"name": "simulated", "interactive": False,
                                     "limitations": []})()

            def execute(self, operation, parameters=None, **kwargs):
                return {"operation": operation, "status": "FAILED",
                        "error": {"message": "the window was not there"},
                        "verification": {"checks": []}}

            def session(self):
                return {"kind": "simulated"}

        results = acceptance.run(Broken(), self.root / "broken", allow_destructive=False,
                                 only=["3"])
        summary = acceptance.summarise(results)
        self.assertFalse(summary["ok"])
        self.assertIn("3 applications", summary["first_failure"])
        self.assertIn("the window was not there", summary["first_failure"])
        self.assertEqual(summary["first_failure"].count("\n"), 0)

    def test_the_input_group_opens_its_own_window_and_proves_the_text_arrived(self):
        # The rule from the brief: never type into a window this run did not open,
        # and never accept "characters sent" as proof that they arrived.
        results = acceptance.run(self.agent, self.root / "input", allow_destructive=True,
                                 only=["2"])
        lines = [item.line() for item in results]
        failed = [item for item in results if item.status == acceptance.FAILED]
        self.assertEqual(failed, [], "\n".join(lines))
        names = [item.name for item in results]
        self.assertIn("a test window is opened and owned by this run", names)
        self.assertIn("the application reports the text it received", names)
        self.assertIn("the test window is closed", names)
        receipt = [item for item in results if item.name == "the application reports the text it received"]
        self.assertEqual(receipt[0].status, acceptance.PASSED, receipt[0].line())

    def test_the_input_group_does_not_claim_a_pass_when_it_cannot_approve(self):
        results = acceptance.run(self.agent, self.root / "input-no", allow_destructive=False,
                                 only=["2"])
        # The check that proves typing is the one that reads the text back; without an
        # approval it is a skip that says typing did not reach the application, not a
        # pass and not a second check that only exists on the failing path.
        typed = [item for item in results
                 if item.name == "the application reports the text it received"]
        self.assertTrue(typed, [item.name for item in results])
        self.assertEqual(typed[0].status, acceptance.SKIPPED, typed[0].line())
        self.assertIn("typing did not reach the application", typed[0].detail)
        self.assertEqual(len(results), len(acceptance.INPUT_CHECKS),
                         "the input group reports the same checks with or without --yes")

    def test_two_runs_in_a_row_both_pass(self):
        # The first version of the script failed its second run on the file its
        # first run left behind, and printed a false FIRST FAILURE. Each run gets
        # its own directory now.
        root = self.root / "twice"
        first = acceptance.run(self.agent, root, allow_destructive=True, only=["4"])
        second = acceptance.run(self.agent, root, allow_destructive=True, only=["4"])
        self.assertEqual(sorted(p.name for p in root.iterdir()), ["run"],
                         "a run left more than its own directory behind")
        for attempt in (first, second):
            failed = [item.line() for item in attempt if item.status == acceptance.FAILED]
            self.assertEqual(failed, [], "\n".join(failed))
        self.assertNotEqual(acceptance.summarise(first)["total"], 0)

    def test_the_capability_matrix_in_the_document_matches_the_table(self):
        # A document that says "45 operations" while the table says 46 is a
        # document that will be quoted wrongly. Parsed, not trusted.
        import re

        from core.host import risk

        document = (Path(__file__).resolve().parent.parent
                    / "docs" / "phase1-host-agent.md").read_text(encoding="utf-8")
        rows = {name: grade for name, grade, _implemented in
                re.findall(r"^\| `([a-z.]+)` \| (\w+) \| (yes|\*\*no\*\*) \|",
                           document, re.M)}
        self.assertTrue(rows, "the capability matrix was not found in the document")
        self.assertEqual(sorted(rows), sorted(risk.OPERATIONS),
                         "the document and the risk table list different operations")
        for name, operation in risk.OPERATIONS.items():
            self.assertEqual(rows[name], operation.risk, name)

    def test_the_summary_counts_add_up(self):
        results = self._run(only=["1", "6"])
        summary = acceptance.summarise(results)
        self.assertEqual(summary["passed"] + summary["failed"] + summary["skipped"],
                         summary["total"])


if __name__ == "__main__":
    unittest.main()
