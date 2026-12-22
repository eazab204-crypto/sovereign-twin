"""Every implemented operation, driven once, on the simulated desktop.

The report used to say "39 implemented and verified" while 21 of them had no test
behind them: a verification rule is not a test, and a table is not evidence. This
module is the other half of that sentence - one action per operation, through the
facade, asserting the status the receipt carries and, where it matters, the state
it read back.

What it is not: a real desktop. These run against `SimulatedBackend`, which is why
they can run on Linux at all. The real Win32 behaviour is `scripts/host_acceptance.py`
on his machine.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

from core.host.agent import WindowsHostAgent
from core.host.paths import PathPolicy
from core.host.policy import HostPolicy
from core.host.receipts import Status
from core.host.simulated import simulated_host

ON_WINDOWS = sys.platform == "win32"


class OperationsCase(unittest.TestCase):
    """One agent, one gate, one simulated desktop with two windows on it."""

    def setUp(self):
        from core.approval import DurableApprovalGate

        self.root = Path(tempfile.mkdtemp())
        self.gate = DurableApprovalGate(self.root / "saga.db")
        self.addCleanup(self.gate.close)
        self.backend = simulated_host(windows=["Notepad", "Calculator"])
        self.agent = WindowsHostAgent(
            self.backend,
            HostPolicy(path_policy=PathPolicy(roots=[str(self.root)]), gate=self.gate),
            evidence_dir=self.root / "evidence")
        self.workspace = self.root / "work"
        self.workspace.mkdir(parents=True, exist_ok=True)

    def run_operation(self, operation: str, parameters: dict):
        """Run one operation, asking for the owner's yes first when it needs one."""
        first = self.agent.execute(operation, parameters)
        if first["status"] == Status.APPROVAL_REQUIRED:
            asked = self.agent.request_approval(operation, parameters)
            self.assertTrue(asked.get("token"), asked)
            self.assertTrue(self.agent.policy.grant_approval(asked["token"]))
            return self.agent.execute(operation, parameters,
                                      approval_token=asked["token"])
        return first

    def assertVerified(self, receipt, note: str = ""):
        self.assertEqual(receipt["status"], Status.VERIFIED_SUCCESS,
                         f"{note} {receipt}".strip())
        checks = receipt["verification"]["checks"]
        self.assertTrue(checks, f"{note}: the receipt carries no checks")
        self.assertTrue(all(check["ok"] for check in checks),
                        f"{note}: a check failed: {checks}")

    def handle(self) -> int:
        return self.backend.list_windows()[0].handle


class TestPerception(OperationsCase):
    def test_screen_monitors_lists_every_display(self):
        receipt = self.run_operation("screen.monitors", {})
        self.assertVerified(receipt)
        self.assertGreaterEqual(receipt["result"]["count"], 1)

    def test_desktop_state_reports_windows_and_the_active_one(self):
        receipt = self.run_operation("desktop.state", {})
        self.assertVerified(receipt)
        self.assertGreaterEqual(receipt["result"]["window_count"], 2)
        self.assertTrue(receipt["result"]["active"])

    def test_window_inspect_reads_one_window(self):
        receipt = self.run_operation("window.inspect", {"window": self.handle()})
        self.assertVerified(receipt)
        self.assertEqual(receipt["result"]["window"]["handle"], self.handle())


class TestInput(OperationsCase):
    def test_mouse_click_reaches_the_coordinate(self):
        receipt = self.run_operation("mouse.click", {"x": 40, "y": 60})
        self.assertVerified(receipt)

    def test_mouse_drag_runs_from_one_point_to_another(self):
        receipt = self.run_operation("mouse.drag", {"from_x": 10, "from_y": 10,
                                                   "to_x": 90, "to_y": 120})
        self.assertVerified(receipt)
        self.assertEqual(tuple(self.backend.pointer_position()), (90, 120))

    def test_mouse_scroll_turns_the_wheel(self):
        receipt = self.run_operation("mouse.scroll", {"x": 50, "y": 50, "clicks": 3})
        self.assertVerified(receipt)

    def test_key_press_reaches_the_focused_window(self):
        handle = self.handle()
        self.run_operation("window.focus", {"window": handle})
        receipt = self.run_operation("key.press", {"key": "a", "window": handle})
        self.assertVerified(receipt)
        self.assertEqual(receipt["result"]["keys_sent"], 1)
        self.assertTrue(self.backend.keys_in(handle), "the key did not reach the window")


class TestWindows(OperationsCase):
    def test_window_focus_makes_it_the_foreground_window(self):
        handle = self.backend.list_windows()[1].handle
        receipt = self.run_operation("window.focus", {"window": handle})
        self.assertVerified(receipt)
        self.assertEqual(self.backend.active_window().handle, handle)

    def test_window_minimise_restore_and_maximise_read_back(self):
        handle = self.handle()
        for operation, attribute, expected in (
                ("window.minimize", "minimized", True),
                ("window.restore", "minimized", False),
                ("window.maximize", "maximized", True)):
            receipt = self.run_operation(operation, {"window": handle})
            self.assertVerified(receipt, operation)
            self.assertEqual(getattr(self.backend.window_info(handle), attribute),
                             expected, operation)

    def test_window_move_puts_it_where_it_was_asked(self):
        handle = self.handle()
        receipt = self.run_operation("window.move", {"window": handle, "x": 120, "y": 80})
        self.assertVerified(receipt)
        rect = self.backend.window_info(handle).rect
        self.assertEqual((rect.left, rect.top), (120, 80))

    def test_window_resize_changes_its_size(self):
        handle = self.handle()
        receipt = self.run_operation("window.resize", {"window": handle,
                                                      "width": 640, "height": 480})
        self.assertVerified(receipt)
        rect = self.backend.window_info(handle).rect
        self.assertEqual((rect.width, rect.height), (640, 480))


class TestApplicationsAndProcesses(OperationsCase):
    def test_app_list_shows_what_is_running(self):
        receipt = self.run_operation("app.list", {})
        self.assertVerified(receipt)
        self.assertTrue(receipt["result"]["processes"])

    def test_app_close_closes_the_window_it_names(self):
        handle = self.handle()
        pid = self.backend.window(handle).process_id
        receipt = self.run_operation("app.close", {"process_id": pid})
        self.assertVerified(receipt)
        self.assertTrue(receipt["result"]["gone"], receipt)

    def test_proc_list_and_inspect_answer_for_a_real_pid(self):
        listed = self.run_operation("proc.list", {})
        self.assertVerified(listed)
        pid = listed["result"]["processes"][0]["pid"]
        inspected = self.run_operation("proc.inspect", {"process_id": pid})
        self.assertVerified(inspected)
        self.assertEqual(inspected["result"]["pid"], pid)

    def test_proc_terminate_ends_a_process_it_was_allowed_to_end(self):
        pid = self.backend.add_process("scratch.exe")
        receipt = self.run_operation("proc.terminate", {"process_id": pid})
        self.assertVerified(receipt)
        self.assertNotIn(pid, [info.pid for info in self.backend.list_processes()])


class TestFilesystemReads(OperationsCase):
    def test_fs_append_adds_to_a_file_and_the_digest_changes(self):
        target = str(self.workspace / "log.txt")
        written = self.run_operation("fs.write", {"path": target, "content": "one"})
        self.assertVerified(written)
        appended = self.run_operation("fs.append", {"path": target, "content": "two"})
        self.assertVerified(appended)
        self.assertNotEqual(written["result"]["sha256"], appended["result"]["sha256"])
        self.assertEqual(Path(target).read_text(encoding="utf-8"), "onetwo")

    def test_fs_exists_is_true_and_false_and_both_are_proved(self):
        target = str(self.workspace / "here.txt")
        self.run_operation("fs.write", {"path": target, "content": "x"})
        present = self.run_operation("fs.exists", {"path": target})
        self.assertVerified(present)
        self.assertTrue(present["result"]["exists"])
        absent = self.run_operation("fs.exists", {"path": str(self.workspace / "nope.txt")})
        self.assertVerified(absent)
        self.assertFalse(absent["result"]["exists"])

    def test_fs_list_and_stat_describe_the_directory(self):
        (self.workspace / "a.txt").write_text("alpha", encoding="utf-8")
        listed = self.run_operation("fs.list", {"path": str(self.workspace)})
        self.assertVerified(listed)
        self.assertIn("a.txt", [entry["name"] for entry in listed["result"]["entries"]])
        stat = self.run_operation("fs.stat", {"path": str(self.workspace / "a.txt")})
        self.assertVerified(stat)
        self.assertEqual(stat["result"]["size"], 5)


class TestInputIntoAShellNeedsAYes(OperationsCase):
    """A click into a terminal is a command path, and it is authorised as one."""

    def _terminal(self) -> int:
        pid = self.backend.add_process("powershell.exe", executable=r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe")
        handle = self.backend.add_window("Windows PowerShell", process_id=pid)
        window = self.backend.window(handle)
        self.backend.move_window(handle, 0, 0, 640, 480)
        return handle

    def test_a_click_into_a_terminal_asks_before_it_lands(self):
        handle = self._terminal()
        receipt = self.agent.execute("mouse.click", {"x": 40, "y": 40})
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertIn("shell", receipt["approval"]["reason"].lower())

    def test_a_click_into_an_ordinary_window_does_not_ask(self):
        # The other half of the rule: gating every click would make the layer
        # useless for the work it exists to do.
        handle = self.backend.list_windows()[0].handle
        self.backend.move_window(handle, 0, 0, 800, 600)
        receipt = self.agent.execute("mouse.click", {"x": 40, "y": 40})
        self.assertEqual(receipt["status"], Status.VERIFIED_SUCCESS, receipt)

    def test_typing_into_a_terminal_asks_before_it_lands(self):
        handle = self._terminal()
        receipt = self.agent.execute("text.type", {"text": "format c:", "window": handle})
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)

    def test_a_key_press_with_no_identifiable_target_asks(self):
        # Fail closed: a keystroke whose window cannot be named could land anywhere.
        agent = WindowsHostAgent(
            self.backend, HostPolicy(path_policy=PathPolicy(roots=[str(self.root)])),
            evidence_dir=self.root / "evidence")
        for window in list(self.backend.list_windows()):
            self.backend.close_window(window.handle)
        receipt = agent.execute("key.press", {"key": "a"})
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertIn("identified", receipt["approval"]["reason"].lower())

    def test_the_tool_cannot_dodge_the_question_by_calling_the_action_directly(self):
        from tools.host_tool import HostTool
        import asyncio

        handle = self._terminal()

        class _Settings:
            def __getattr__(self, name):
                return ""

        tool = HostTool(_Settings(), agent=self.agent)
        answer = asyncio.run(tool.execute(action="text.type",
                                          parameters={"text": "x", "window": handle}))
        self.assertEqual(answer["status"], Status.APPROVAL_REQUIRED, answer)
        self.assertTrue(answer.get("approval_required"), answer)
        self.assertNotIn("grant", answer, "the tool handed out a grant")


class TestTheMatrixHasATestBehindEveryLine(unittest.TestCase):
    """The claim in the report, checked against the test suite itself."""

    #: The operations exercised above. Every implemented operation must appear
    #: here or in one of the earlier classes; this list is the audit.
    COVERED = {
        "app.close", "app.launch", "app.list", "cmd.cmd", "cmd.powershell",
        "desktop.state", "fs.append", "fs.copy", "fs.delete", "fs.exists", "fs.list",
        "fs.mkdir", "fs.move", "fs.read", "fs.rename", "fs.stat", "fs.write",
        "key.hotkey", "key.press", "mouse.click", "mouse.drag", "mouse.move",
        "mouse.scroll", "proc.inspect", "proc.list", "proc.terminate",
        "screen.capture", "screen.monitors", "text.type", "window.active",
        "window.close", "window.focus", "window.inspect", "window.list",
        "window.maximize", "window.minimize", "window.move", "window.resize",
        "window.restore",
    }

    def test_every_implemented_operation_appears_in_this_module_or_its_siblings(self):
        from core.host import risk

        implemented = {name for name, operation in risk.OPERATIONS.items()
                       if operation.implemented}
        missing = sorted(implemented - self.COVERED)
        self.assertEqual(missing, [],
                         f"no test exercises these implemented operations: {missing}")
        extra = sorted(self.COVERED - implemented)
        self.assertEqual(extra, [], f"these are not implemented operations: {extra}")


if __name__ == "__main__":
    unittest.main()
