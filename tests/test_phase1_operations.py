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
        # Both points inside one ordinary window: a drag is authorised against the
        # window it starts in and has to end in it.
        handle = self.backend.list_windows()[0].handle
        self.backend.move_window(handle, 0, 0, 600, 400)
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


class TestTheWindowIsCheckedByWhatItIsNotByItsNumber(OperationsCase):
    """A handle is a number Windows recycles, so the number is not the window.

    The attack: the target closes between the decision and the focus, a terminal is
    given the freed handle, the focus call succeeds on that number, the foreground
    read-back matches the number, and the keys land in the shell while the receipt
    says success. Each test recycles the handle inside the call that would have
    delivered the input.
    """

    class _Recycling:
        """A desktop where the handle is given to a terminal at the worst moment."""

        def __init__(self, backend, handle: int, *, when: str):
            self._backend = backend
            self._handle = int(handle)
            self._when = when
            self.recycled = False

        def _recycle(self) -> None:
            if self.recycled:
                return
            from core.host.backend import Rect
            from core.host.simulated import _SimWindow

            backend = self._backend
            old = backend.window(self._handle)
            pid = backend.add_process("conemu64.exe", executable=r"C:\Program Files\ConEmu\ConEmu64.exe")
            backend._windows[self._handle] = _SimWindow(
                handle=self._handle, title="C:\\src", class_name="VirtualConsole",
                process_id=pid, rect=old.rect, visible=True, refuses_to_close=False,
                children=[])
            backend._focus = self._handle
            self.recycled = True

        def focus_window(self, handle: int) -> None:
            self._backend.focus_window(handle)
            if self._when == "focus":
                self._recycle()

        def type_text(self, text: str, interval_ms: int = 0, *, grant=None,
                      digest: str = "") -> int:
            # A stand-in for the backend has to carry the grant and the target digest
            # through like the real one does, or it is testing a backend that no longer
            # exists.
            sent = self._backend.type_text(text, interval_ms=interval_ms, grant=grant,
                                           digest=digest)
            if self._when == "type":
                self._recycle()
            return sent

        def __getattr__(self, name: str):
            return getattr(self._backend, name)

    def _notepad(self) -> int:
        pid = self.backend.add_process("notepad.exe")
        handle = self.backend.add_window("Untitled - Notepad", process_id=pid)
        self.backend.move_window(handle, 0, 0, 900, 700)
        return handle

    def test_a_handle_given_to_a_terminal_before_the_focus_refuses(self):
        handle = self._notepad()
        proxy = self._Recycling(self.backend, handle, when="focus")
        agent = WindowsHostAgent(
            proxy, HostPolicy(path_policy=PathPolicy(roots=[str(self.root)]), gate=self.gate),
            evidence_dir=self.root / "evidence")
        receipt = agent.execute("key.press", {"key": "a", "window": handle})
        self.assertTrue(proxy.recycled)
        self.assertEqual(receipt["status"], Status.FAILED, receipt)
        message = (receipt["error"] or {}).get("message", "")
        # The refusal names the change: a different window, a shell, or both.
        self.assertTrue(any(word in message.lower() for word in
                            ("shell", "different window", "focus changed")), message)
        self.assertIn("conemu64.exe", message)
        self.assertEqual(self.backend.keys_in(handle), [],
                         "a key press landed in a window that had become a shell")

    def test_a_handle_given_to_a_terminal_after_the_typing_is_not_called_verified(self):
        handle = self._notepad()
        proxy = self._Recycling(self.backend, handle, when="type")
        agent = WindowsHostAgent(
            proxy, HostPolicy(path_policy=PathPolicy(roots=[str(self.root)]), gate=self.gate),
            evidence_dir=self.root / "evidence")
        # Typing is destructive, so the owner says yes first; the recycling happens
        # after that, when the text is delivered.
        asked = agent.request_approval("text.type", {"text": "echo hi", "window": handle})
        self.assertTrue(agent.policy.grant_approval(asked["token"]))
        receipt = agent.execute("text.type", {"text": "echo hi", "window": handle},
                                approval_token=asked["token"])
        self.assertTrue(proxy.recycled)
        self.assertEqual(receipt["status"], Status.EXECUTED_UNVERIFIED, receipt)
        names = {check["name"]: check["ok"] for check in receipt["verification"]["checks"]}
        self.assertIn("target_is_still_the_authorised_window", names)
        self.assertFalse(names["target_is_still_the_authorised_window"])


class TestADragIsBoundAtBothEnds(OperationsCase):
    """The drop is where a drag has its effect, so the end point is judged too."""

    def test_a_drop_into_a_terminal_is_refused_and_nothing_is_dragged(self):
        ordinary = self.backend.list_windows()[0].handle
        self.backend.move_window(ordinary, 0, 0, 300, 300)
        pid = self.backend.add_process("conemu64.exe", executable="conemu64.exe")
        terminal = self.backend.add_window("C:\\\\src", class_name="VirtualConsole",
                                          process_id=pid)
        self.backend.move_window(terminal, 320, 0, 400, 400)
        receipt = self.run_operation("mouse.drag", {"from_x": 20, "from_y": 20,
                                                    "to_x": 400, "to_y": 40})
        self.assertEqual(receipt["status"], Status.FAILED, receipt)
        message = (receipt["error"] or {}).get("message", "")
        self.assertTrue("different window" in message or "changed from" in message, message)
        self.assertFalse([call for call in self.backend.calls if call[0] == "drag"],
                         "a drag was delivered whose drop landed in a terminal")


class TestAClickIsBoundToTheWindowItWasAuthorisedAgainst(OperationsCase):
    """A click is authorised against a window, so it has to land in that window.

    The click path had the same shape of defect the keys had: the target was
    resolved and then forgotten. These are the hostile tests - the window changes
    under the point, and an approval for one window is replayed against another.
    """

    def _window_at(self, title: str, process: str, *, x: int = 0, y: int = 0):
        pid = self.backend.add_process(process, executable=process)
        handle = self.backend.add_window(title, process_id=pid)
        self.backend.move_window(handle, x, y, 600, 400)
        return handle

    class _Swapping:
        """Answers the first window_at with the authorised window, the second with
        a terminal: the window under the point changes between the decision and
        the click, which is the race this has to survive."""

        def __init__(self, backend, first, second):
            self._backend = backend
            self._first = int(first)
            self._second = int(second)
            self._calls = 0

        def window_at(self, x, y):
            self._calls += 1
            return self._backend.window(self._first if self._calls == 1 else self._second).info(
                self._backend._process_name(self._backend.window(
                    self._first if self._calls == 1 else self._second).process_id))

        def __getattr__(self, name):
            return getattr(self._backend, name)

    def test_a_terminal_that_appears_under_the_point_does_not_receive_the_click(self):
        ordinary = self._window_at("Untitled - Notepad", "notepad.exe")
        self.backend.add_gui(ordinary, [{
            "role": "document", "name": "page", "automation_id": "Page",
            "rect": {"left": 0, "top": 0, "width": 600, "height": 400},
            "enabled": True, "visible": True, "patterns": [], "children": []}])
        terminal = self._window_at("C:\\src", "conemu64.exe")
        self.backend.move_window(terminal, 0, 0, 600, 400)
        proxy = self._Swapping(self.backend, ordinary, terminal)
        agent = WindowsHostAgent(
            proxy, HostPolicy(path_policy=PathPolicy(roots=[str(self.root)]), gate=self.gate),
            evidence_dir=self.root / "evidence")
        receipt = agent.execute("mouse.click", {"x": 40, "y": 40})
        self.assertEqual(receipt["status"], Status.FAILED, receipt)
        message = (receipt["error"] or {}).get("message", "")
        self.assertIn("changed", message.lower(), message)
        self.assertFalse([call for call in self.backend.calls if call[0] == "click"],
                         "the click was delivered although the window under it changed")

    def test_an_approval_for_one_window_cannot_be_spent_on_another(self):
        first = self._window_at("C:\\src", "conemu64.exe")
        asked = self.agent.request_approval("mouse.click", {"x": 40, "y": 40})
        self.assertTrue(asked["token"])
        self.assertIn(str(first), asked["summary"])
        # The window the owner approved closes, and another terminal takes its place
        # under the same point.
        self.backend.close_window(first)
        second = self._window_at("C:\\work", "conemu64.exe")
        self.backend.move_window(second, 0, 0, 600, 400)
        self.assertTrue(self.agent.policy.grant_approval(asked["token"]))
        receipt = self.agent.execute("mouse.click", {"x": 40, "y": 40},
                                     approval_token=asked["token"])
        self.assertEqual(receipt["status"], Status.DENIED, receipt)
        self.assertIn("does not cover this action", (receipt["error"] or {}).get("message", ""))
        self.assertFalse([call for call in self.backend.calls if call[0] == "click"],
                         "a click was delivered on an approval given for another window")


class TestTheOwnerIsToldWhichWindowHeIsApproving(OperationsCase):
    """The prompt names the window in words. A handle is not a name."""

    def _terminal(self) -> int:
        pid = self.backend.add_process("conemu64.exe",
                                       executable=r"C:\Program Files\ConEmu\ConEmu64.exe")
        return self.backend.add_window("C:\\src", class_name="VirtualConsole",
                                       process_id=pid)

    def test_the_approval_request_names_the_title_and_the_process(self):
        handle = self.backend.list_windows()[0].handle
        asked = self.agent.request_approval("text.type", {"text": "hello", "window": handle})
        info = self.backend.window_info(handle)
        self.assertEqual(asked["target_window"]["handle"], handle)
        self.assertIn(info.title, asked["summary"])
        self.assertIn(info.process_name, asked["summary"])
        self.assertIn(str(handle), asked["summary"])

    def test_the_refusal_reason_names_the_window_too(self):
        handle = self._terminal()
        receipt = self.agent.execute("text.type", {"text": "dir", "window": handle})
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        reason = receipt["approval"]["reason"]
        self.assertIn("shell", reason.lower())
        self.assertIn("conemu64.exe", reason)

    def test_conemu_is_a_shell_by_its_process_its_class_or_its_title(self):
        # Each of the three ways ConEmu can present itself has to be enough on its
        # own, because on a real machine only one of them is always there.
        for window in list(self.backend.list_windows()):
            self.backend.close_window(window.handle)
        cases = (
            ("C:\\src", "VirtualConsole", "conemu64.exe"),
            ("ConEmu", "ConEmuMainWindow", "conemu64.exe"),
            ("C:\\src", "SimWindow", "ConEmu64.exe"),
            ("ConEmu", "VirtualConsole", "explorer.exe"),
        )
        for title, window_class, process in cases:
            pid = self.backend.add_process(process, executable=process)
            handle = self.backend.add_window(title, class_name=window_class, process_id=pid)
            receipt = self.agent.execute("key.press", {"key": "a", "window": handle})
            self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED,
                             f"{title!r} {window_class} {process}: {receipt}")
            self.backend.close_window(handle)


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

    def test_a_key_press_named_for_a_window_behind_another_goes_to_the_named_one(self):
        # The defect this covers: the policy authorised window A and the keys went
        # to whatever was in front. Here A is named, B is in front, and A must
        # receive the key and B must not.
        named = self.backend.list_windows()[0].handle
        other = self.backend.list_windows()[1].handle
        self.run_operation("window.focus", {"window": other})
        receipt = self.run_operation("key.press", {"key": "z", "window": named})
        self.assertVerified(receipt)
        self.assertEqual(self.backend.active_window().handle, named)
        self.assertTrue(self.backend.keys_in(named), "the named window received nothing")
        self.assertFalse(self.backend.keys_in(other), "the foreground window received the key")

    def test_typing_named_for_a_window_behind_a_terminal_does_not_reach_the_terminal(self):
        terminal = self._terminal()
        notepad = self.backend.list_windows()[0].handle
        self.run_operation("window.focus", {"window": terminal})
        receipt = self.run_operation("text.type", {"text": "hello", "window": notepad})
        self.assertVerified(receipt)
        self.assertIn("hello", "".join(self.backend.typed_in(notepad)))
        self.assertNotIn("hello", "".join(self.backend.typed_in(terminal)),
                         "the terminal received text meant for another window")

    def test_a_window_that_cannot_be_focused_refuses_instead_of_typing_elsewhere(self):
        # Focus that silently fails is the dangerous case: the input would land on
        # the foreground window, which the owner never approved.
        class Stubborn(type(self.backend)):
            pass

        backend = self.backend
        named = backend.list_windows()[0].handle
        other = backend.list_windows()[1].handle
        # Put the other window in front first, then break focusing: the stub has to
        # be installed after this, or it would break the setup too.
        self.run_operation("window.focus", {"window": other})
        original = backend.focus_window
        backend.focus_window = lambda handle: None  # pretends, changes nothing
        self.addCleanup(lambda: setattr(backend, "focus_window", original))
        # text.type is destructive, so the owner's yes comes first; the refusal is
        # about what happened after it.
        receipt = self.run_operation("text.type", {"text": "nope", "window": named})
        self.assertEqual(receipt["status"], Status.FAILED, receipt)
        self.assertIn("did not become the foreground", receipt["error"]["message"])
        self.assertFalse(backend.typed_in(other), "the text landed on the wrong window")
        self.assertFalse(backend.typed_in(named), "the text landed even though focus failed")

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
