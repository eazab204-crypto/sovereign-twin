"""The acceptance checks, run where a desktop exists in memory.

This is the same code path the owner runs on his laptop, against the simulated
backend. It proves the checks work and that a failure comes back as one readable
line. It is not evidence about a real desktop, and the skips say so.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

from core.host import acceptance
from core.host.agent import WindowsHostAgent
from core.host.paths import PathPolicy
from core.host.policy import HostPolicy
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

    def test_the_summary_counts_add_up(self):
        results = self._run(only=["1", "6"])
        summary = acceptance.summarise(results)
        self.assertEqual(summary["passed"] + summary["failed"] + summary["skipped"],
                         summary["total"])


if __name__ == "__main__":
    unittest.main()
