"""A selection made by one keystroke, and the keystroke that acts on it.

Ctrl+A then Delete is two actions that are safe apart and destructive together. This
module covers the sequence as a sequence: the fourteen cases the review named, each
asserting both what the layer decided and whether the input was allowed to run.

The distinction that matters is not "Ctrl+A is dangerous". It is what the select-all
selected: text in a text field is ordinary editing and must not be blocked, a file in
a list is not, and a control whose selection semantics nobody can state is never
assumed safe.

Every test here drives the real facade - authorisation, the grant, the driver - rather
than the classification alone, because the question is not "what did it think" but
"did the keystroke reach the window".
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from core.host import gui
from core.host.agent import WindowsHostAgent
from core.host.paths import PathPolicy
from core.host.policy import HostPolicy
from core.host.receipts import Status
from core.host.simulated import simulated_host


class SequenceCase(unittest.TestCase):
    """Two windows on a simulated desktop, and a clock the test owns."""

    def setUp(self):
        from core.approval import DurableApprovalGate

        self.root = Path(tempfile.mkdtemp())
        self.gate = DurableApprovalGate(self.root / "saga.db")
        self.addCleanup(self.gate.close)
        self.now = [1_000_000.0]
        self.backend = simulated_host(windows=["Explorer", "Editor"])
        self.explorer = self.backend.list_windows()[0].handle
        self.editor = self.backend.list_windows()[1].handle
        self.backend.move_window(self.explorer, 0, 0, 800, 600)
        self.backend.move_window(self.editor, 900, 0, 800, 600)
        self.agent = WindowsHostAgent(
            self.backend,
            HostPolicy(path_policy=PathPolicy(roots=[str(self.root)]), gate=self.gate),
            evidence_dir=self.root / "evidence", clock=lambda: self.now[0])

    # -- trees -----------------------------------------------------------
    def _node(self, role: str, name: str, *, focused: bool = False, patterns=(),
              x: int = 0, y: int = 0, width: int = 800, height: int = 400):
        return {"role": role, "name": name, "automation_id": name.replace(" ", ""),
                "rect": {"left": x, "top": y, "width": width, "height": height},
                "enabled": True, "visible": True, "patterns": list(patterns),
                "focused": focused, "children": []}

    def _file_list(self, handle: int) -> None:
        """An Explorer-shaped list with one file focused."""
        item = self._node("listitem", "Report.docx", focused=True,
                          patterns=["selection_item"], y=20, height=20)
        listing = self._node("list", "Items")
        listing["children"] = [item]
        self.backend.add_gui(handle, [listing])

    def _grid(self, handle: int) -> None:
        row = self._node("dataitem", "row 1", focused=True, patterns=["selection_item"],
                         y=20, height=20)
        grid = self._node("datagrid", "Records")
        grid["children"] = [row]
        self.backend.add_gui(handle, [grid])

    def _editor_field(self, handle: int, *, role: str = "edit") -> None:
        self.backend.add_gui(handle, [self._node(role, "Document", focused=True,
                                                 patterns=["value", "text"])])

    # -- input -----------------------------------------------------------
    def _press(self, handle: int, key: str, modifiers=()):
        return self.agent.execute("key.press", {"key": key,
                                                "modifiers": list(modifiers),
                                                "window": handle})

    def _hotkey(self, handle: int, *keys: str):
        return self.agent.execute("key.hotkey", {"keys": list(keys), "window": handle})

    def _approved_press(self, handle: int, key: str, modifiers=()):
        params = {"key": key, "modifiers": list(modifiers), "window": handle}
        asked = self.agent.request_approval("key.press", params)
        self.assertTrue(self.agent.policy.grant_approval(asked["token"]))
        return self.agent.execute("key.press", params, approval_token=asked["token"])

    def _keys_sent(self, handle: int):
        return self.backend.window(handle).keys


class TestExplorerSelectAllThenDelete(SequenceCase):
    """A file list: the selection is files, and deleting it is not editing."""

    def test_select_all_then_delete_asks(self):
        self._file_list(self.explorer)
        self.assertEqual(self._press(self.explorer, "a", ["ctrl"])["status"],
                         Status.VERIFIED_SUCCESS)
        receipt = self._press(self.explorer, "Delete")
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertIn("select-all", receipt["approval"]["reason"].lower())
        self.assertEqual(len(self._keys_sent(self.explorer)), 1,
                         "the Delete was delivered before the owner said yes")

    def test_select_all_then_backspace_asks(self):
        self._file_list(self.explorer)
        self._press(self.explorer, "a", ["ctrl"])
        receipt = self._press(self.explorer, "Backspace")
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertIn("select-all", receipt["approval"]["reason"].lower())

    def test_shift_delete_asks_without_any_select_all(self):
        self._file_list(self.explorer)
        receipt = self._press(self.explorer, "Delete", ["shift"])
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertIn("recycle bin", receipt["approval"]["reason"].lower())

    def test_the_sequence_recorded_by_a_hotkey_is_the_same_sequence(self):
        # Ctrl+A arrives as key.hotkey from one caller and key.press from another.
        # A hotkey is approved on its own - it is a shortcut, and a shortcut is a
        # command - so the sequence test approves it and then asks the real question.
        self._file_list(self.explorer)
        params = {"keys": ["ctrl", "a"], "window": self.explorer}
        asked = self.agent.request_approval("key.hotkey", params)
        self.assertTrue(self.agent.policy.grant_approval(asked["token"]))
        self.assertEqual(self.agent.execute("key.hotkey", params,
                                            approval_token=asked["token"])["status"],
                         Status.VERIFIED_SUCCESS)
        receipt = self._press(self.explorer, "Delete")
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertIn("select-all", receipt["approval"]["reason"].lower())


class TestDataGridSelectAllThenDelete(SequenceCase):
    """A grid is not a text field: its selection is records."""

    def test_select_all_then_delete_asks(self):
        self._grid(self.explorer)
        self._press(self.explorer, "a", ["ctrl"])
        receipt = self._press(self.explorer, "Delete")
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertIn("select-all", receipt["approval"]["reason"].lower())


class TestTextEditorSelectAllThenDelete(SequenceCase):
    """The case the rule must not break: this is what the field is for."""

    def test_select_all_then_delete_is_ordinary_editing(self):
        self._editor_field(self.editor)
        self.assertEqual(self._press(self.editor, "a", ["ctrl"])["status"],
                         Status.VERIFIED_SUCCESS)
        receipt = self._press(self.editor, "Delete")
        self.assertEqual(receipt["status"], Status.VERIFIED_SUCCESS, receipt)
        self.assertEqual(len(self._keys_sent(self.editor)), 2)
        self.assertIn("edits text", receipt["gui"]["reason"])

    def test_select_all_then_backspace_is_ordinary_editing(self):
        self._editor_field(self.editor)
        self._press(self.editor, "a", ["ctrl"])
        receipt = self._press(self.editor, "Backspace")
        self.assertEqual(receipt["status"], Status.VERIFIED_SUCCESS, receipt)

    def test_delete_without_a_select_all_is_ordinary_editing(self):
        self._editor_field(self.editor)
        receipt = self._press(self.editor, "Delete")
        self.assertEqual(receipt["status"], Status.VERIFIED_SUCCESS, receipt)


class TestTheStateIsNotCarriedAnywhereItDoesNotBelong(SequenceCase):
    """A stale selection is worse than none: it claims something about a place."""

    def test_a_focus_change_drops_it(self):
        self._file_list(self.explorer)
        self._press(self.explorer, "a", ["ctrl"])
        # The focus moves to a text field in the same window: the select-all was about
        # the list, and the field has nothing selected.
        self._editor_field(self.explorer)
        receipt = self._press(self.explorer, "Delete")
        self.assertEqual(receipt["status"], Status.VERIFIED_SUCCESS, receipt)
        self.assertNotIn("select-all", receipt["gui"]["reason"].lower())

    def test_a_window_change_drops_it(self):
        self._file_list(self.explorer)
        self._editor_field(self.editor)
        self._press(self.explorer, "a", ["ctrl"])
        receipt = self._press(self.editor, "Delete")
        self.assertEqual(receipt["status"], Status.VERIFIED_SUCCESS, receipt)
        self.assertNotIn("select-all", receipt["gui"]["reason"].lower())

    def test_a_process_change_drops_it(self):
        self._file_list(self.explorer)
        self._press(self.explorer, "a", ["ctrl"])
        # Same handle, same class, same controls - a different process. Windows
        # recycles handles, and a state that survives that describes a window that is
        # no longer there.
        other = self.backend.add_process("other.exe")
        self.backend.window(self.explorer).process_id = other
        receipt = self._press(self.explorer, "Delete")
        self.assertNotIn("select-all", receipt["gui"]["reason"].lower())

    def test_a_dialog_context_change_drops_it(self):
        self._editor_field(self.editor, role="document")
        self._press(self.editor, "a", ["ctrl"])
        # The same control inside a dialog whose text says what is about to happen.
        self.backend.add_gui(self.editor, [{
            "role": "window", "name": "Delete everything?", "automation_id": "",
            "rect": {"left": 0, "top": 0, "width": 800, "height": 600},
            "enabled": True, "visible": True, "patterns": [],
            "children": [
                {"role": "text", "name": "This cannot be undone.", "automation_id": "",
                 "rect": {"left": 10, "top": 10, "width": 400, "height": 20},
                 "enabled": True, "visible": True, "patterns": [], "children": []},
                self._node("document", "Document", focused=True),
            ]}])
        receipt = self._press(self.editor, "Delete")
        self.assertNotIn("select-all", receipt["gui"]["reason"].lower())

    def test_an_unknown_focus_asks(self):
        self._file_list(self.explorer)
        self._press(self.explorer, "a", ["ctrl"])
        self.backend.add_gui(self.explorer, [])
        receipt = self._press(self.explorer, "Delete")
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)

    def test_an_expired_sequence_is_not_believed(self):
        self._editor_field(self.editor, role="document")
        self._press(self.editor, "a", ["ctrl"])
        self.now[0] += gui.SEQUENCE_TTL_S + 1
        receipt = self._press(self.editor, "Delete")
        self.assertNotIn("select-all", receipt["gui"]["reason"].lower())
        self.assertFalse(receipt["gui"]["sequence"]["expanded"])

    def test_a_navigation_key_keeps_the_question_and_says_why(self):
        self._editor_field(self.editor, role="document")
        self._press(self.editor, "a", ["ctrl"])
        self._press(self.editor, "Down")
        receipt = self._press(self.editor, "Delete")
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertIn("no longer known", receipt["approval"]["reason"].lower())

    def test_a_click_ends_the_sequence(self):
        self._editor_field(self.editor, role="document")
        self._press(self.editor, "a", ["ctrl"])
        self.agent.execute("mouse.click", {"x": 10, "y": 10})
        receipt = self._press(self.editor, "Delete")
        self.assertNotIn("select-all", receipt["gui"]["reason"].lower())

    def test_typing_ends_the_sequence(self):
        self._editor_field(self.editor, role="document")
        self._press(self.editor, "a", ["ctrl"])
        params = {"text": "x", "window": self.editor}
        asked = self.agent.request_approval("text.type", params)
        self.assertTrue(self.agent.policy.grant_approval(asked["token"]))
        self.agent.execute("text.type", params, approval_token=asked["token"])
        receipt = self._press(self.editor, "Delete")
        self.assertNotIn("select-all", receipt["gui"]["reason"].lower())


class TestTheApprovalIsBoundToTheSelection(SequenceCase):
    """A yes for "delete everything selected" is not a yes for anything else."""

    def test_an_approval_does_not_survive_a_focus_change(self):
        self._file_list(self.explorer)
        self._press(self.explorer, "a", ["ctrl"])
        params = {"key": "Delete", "window": self.explorer}
        asked = self.agent.request_approval("key.press", params)
        self.assertTrue(self.agent.policy.grant_approval(asked["token"]))
        # A different file has the focus by the time the owner answers: the question
        # was about one control and the answer would land on another.
        listing = self._node("list", "Items")
        listing["children"] = [self._node("listitem", "Budget.xlsx", focused=True,
                                          patterns=["selection_item"], y=20, height=20)]
        self.backend.add_gui(self.explorer, [listing])
        receipt = self.agent.execute("key.press", params, approval_token=asked["token"])
        self.assertEqual(receipt["status"], Status.DENIED, receipt)
        self.assertEqual(len(self._keys_sent(self.explorer)), 1,
                         "the Delete was delivered to a target nobody approved")

    def test_an_approval_does_not_survive_the_selection_going_away(self):
        self._file_list(self.explorer)
        self._press(self.explorer, "a", ["ctrl"])
        params = {"key": "Delete", "window": self.explorer}
        asked = self.agent.request_approval("key.press", params)
        self.assertTrue(self.agent.policy.grant_approval(asked["token"]))
        # The selection is gone: same control, different action.
        self.now[0] += gui.SEQUENCE_TTL_S + 1
        receipt = self.agent.execute("key.press", params, approval_token=asked["token"])
        self.assertEqual(receipt["status"], Status.DENIED, receipt)
        self.assertEqual(len(self._keys_sent(self.explorer)), 1)

    def test_the_selection_state_is_in_the_bound_identity(self):
        self._file_list(self.explorer)
        before = self.agent.request_approval("key.press", {"key": "Delete",
                                                           "window": self.explorer})
        self._press(self.explorer, "a", ["ctrl"])
        after = self.agent.request_approval("key.press", {"key": "Delete",
                                                          "window": self.explorer})
        self.assertNotEqual(before["digest"], after["digest"],
                            "a Delete with everything selected binds like a Delete of "
                            "one item")
        self.assertIn("ctx=", after["target"])


class TestTheStateMachineItself(unittest.TestCase):
    """The rules, without a desktop: what each field of the state is for."""

    def test_a_select_all_is_bound_to_window_process_class_control_and_context(self):
        state = gui.next_key_state(None, "a", ["ctrl"], window=1, control="c",
                                   context="x", now=100.0, process="app.exe",
                                   window_class="SimWindow")
        self.assertTrue(state.live(window=1, control="c", context="x", now=110.0,
                                   process="app.exe", window_class="SimWindow"))
        for wrong in ({"process": "other.exe"}, {"window_class": "Other"},
                      {"window": 2}, {"control": "d"}, {"context": "y"}):
            fields = {"window": 1, "control": "c", "context": "x", "now": 110.0,
                      "process": "app.exe", "window_class": "SimWindow"}
            fields.update(wrong)
            self.assertFalse(state.live(**fields), wrong)

    def test_navigation_is_remembered_rather_than_forgotten(self):
        first = gui.next_key_state(None, "a", ["ctrl"], window=1, control="c",
                                   context="x", now=100.0)
        moved = gui.next_key_state(first, "Down", (), window=1, control="c",
                                   context="x", now=101.0)
        self.assertTrue(moved.selection_expanded)
        self.assertTrue(moved.navigated)
        again = gui.next_key_state(moved, "a", ["ctrl"], window=1, control="c",
                                   context="x", now=102.0)
        self.assertFalse(again.navigated)

    def test_a_select_all_in_another_place_starts_a_new_state(self):
        first = gui.next_key_state(None, "a", ["ctrl"], window=1, control="c",
                                   context="x", now=100.0)
        elsewhere = gui.next_key_state(first, "Delete", (), window=2, control="c",
                                       context="x", now=101.0)
        self.assertFalse(elsewhere.selection_expanded)

    def test_the_state_expires(self):
        state = gui.next_key_state(None, "a", ["ctrl"], window=1, control="c",
                                   context="x", now=100.0)
        self.assertTrue(state.live(window=1, control="c", context="x",
                                   now=100.0 + gui.SEQUENCE_TTL_S))
        self.assertFalse(state.live(window=1, control="c", context="x",
                                    now=100.0 + gui.SEQUENCE_TTL_S + 0.5))
