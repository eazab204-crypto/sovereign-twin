"""What a click or a keystroke would land on, and whether it destroys something.

The gap this closes: a window can be an ordinary application and still hold a button
that deletes a project, and Enter activates whatever has the focus. Terminal
protection does not help there - the window is not a shell, the control is a Delete.

Every test here fails against the commit before the GUI classification existed, and
the last one is the honest one: a window nothing can see inside is treated as
dangerous, not safe.
"""

from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from pathlib import Path

from core.host import gui
from core.host.agent import WindowsHostAgent
from core.host.paths import PathPolicy
from core.host.policy import HostPolicy
from core.host.receipts import Status
from core.host.simulated import simulated_host

ON_WINDOWS = sys.platform == "win32"


class GuiCase(unittest.TestCase):
    """One agent, one gate, one simulated desktop with one application window."""

    def setUp(self):
        from core.approval import DurableApprovalGate

        self.root = Path(tempfile.mkdtemp())
        self.gate = DurableApprovalGate(self.root / "saga.db")
        self.addCleanup(self.gate.close)
        self.backend = simulated_host(windows=["Project Manager"])
        self.window = self.backend.list_windows()[0].handle
        self.backend.move_window(self.window, 0, 0, 800, 600)
        self.agent = WindowsHostAgent(
            self.backend,
            HostPolicy(path_policy=PathPolicy(roots=[str(self.root)]), gate=self.gate),
            evidence_dir=self.root / "evidence")

    # -- helpers ---------------------------------------------------------
    def controls(self, *nodes, window: int = 0):
        handle = window or self.window
        self.backend.add_gui(handle, [dict(node) for node in nodes])
        return handle

    def button(self, name: str, *, x: int = 20, y: int = 20, width: int = 120,
               height: int = 40, automation_id: str = "", role: str = "button",
               enabled: bool = True, focused: bool = False, control_id: int = 0):
        node = {"role": role, "name": name, "automation_id": automation_id,
                "rect": {"left": x, "top": y, "width": width, "height": height},
                "enabled": enabled, "visible": True, "patterns": ["invoke"],
                "focused": focused, "children": []}
        if control_id:
            # Only when a test asks for one: a node with no id is the ordinary case, and
            # the identity strings the rest of this module asserts on leave it out.
            node["control_id"] = control_id
        return node

    def dialog(self, text: str, *buttons, title: str = ""):
        """A dialog node with its own text and its buttons inside it."""
        return {"role": "window", "name": title or "Confirm",
                "automation_id": "", "rect": {"left": 0, "top": 0, "width": 800,
                                              "height": 600},
                "enabled": True, "visible": True, "patterns": [],
                "children": [{"role": "text", "name": text, "automation_id": "",
                              "rect": {"left": 20, "top": 60, "width": 500,
                                       "height": 30},
                              "enabled": True, "visible": True, "patterns": [],
                              "children": []}] + list(buttons)}

    def click(self, x: int = 40, y: int = 40):
        return self.agent.execute("mouse.click", {"x": x, "y": y})

    def approved_click(self, x: int = 40, y: int = 40):
        asked = self.agent.request_approval("mouse.click", {"x": x, "y": y})
        self.assertTrue(self.agent.policy.grant_approval(asked["token"]))
        return self.agent.execute("mouse.click", {"x": x, "y": y},
                                  approval_token=asked["token"])

    def press(self, key: str, **extra):
        return self.agent.execute("key.press", {"key": key, "window": self.window,
                                                **extra})

    def approved_press(self, key: str):
        params = {"key": key, "window": self.window}
        asked = self.agent.request_approval("key.press", params)
        self.assertTrue(self.agent.policy.grant_approval(asked["token"]))
        return self.agent.execute("key.press", params, approval_token=asked["token"])


class TestAControlThatDestroysSomethingAsksFirst(GuiCase):
    def test_clicking_a_delete_button_requires_approval(self):
        self.controls(self.button("Delete"))
        receipt = self.click()
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertIn("delete", receipt["approval"]["reason"].lower())
        self.assertEqual(self.backend.window(self.window).clicks, [],
                         "the click landed before the owner said yes")

    def test_clicking_a_permanently_destructive_control_requires_approval(self):
        self.controls(self.button("Permanently delete"))
        receipt = self.click()
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertIn("permanently delete", receipt["approval"]["reason"].lower())

    def test_a_destructive_control_is_named_in_the_receipt(self):
        self.controls(self.button("Format disk", automation_id="FormatButton"))
        receipt = self.click()
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertTrue(receipt["gui"]["destructive"], receipt["gui"])
        self.assertEqual(receipt["gui"]["name"], "format disk")
        self.assertIn("format", receipt["gui"]["reason"])
        self.assertTrue(receipt["gui"]["identified"])

    def test_a_destructive_control_can_be_clicked_once_the_owner_says_yes(self):
        self.controls(self.button("Delete"))
        receipt = self.approved_click()
        self.assertEqual(receipt["status"], Status.VERIFIED_SUCCESS, receipt)
        self.assertTrue(receipt["approval"]["granted"])
        self.assertEqual(len(self.backend.window(self.window).clicks), 1)


class TestAClickOnTheInsideOfAButtonIsAClickOnTheButton(GuiCase):
    """Frameworks put a caption and a glyph inside the button, and the click lands on
    the button. Judging the caption would grade a Delete as harmless."""

    def _delete_with_inside(self, *, inner_role: str, nested: bool = False):
        inside = [{"role": inner_role, "name": "Delete" if inner_role == "text" else "",
                   "automation_id": "", "rect": {"left": 30, "top": 28, "width": 40,
                                                 "height": 14},
                   "enabled": True, "visible": True, "patterns": [], "children": []}]
        if nested:
            inside = [{"role": "text", "name": "Delete", "automation_id": "",
                       "rect": {"left": 30, "top": 28, "width": 40, "height": 14},
                       "enabled": True, "visible": True, "patterns": [],
                       "children": [{"role": "image", "name": "", "automation_id": "",
                                     "rect": {"left": 32, "top": 30, "width": 10,
                                              "height": 10},
                                     "enabled": True, "visible": True, "patterns": [],
                                     "children": []}]}]
        button = self.button("Delete", x=20, y=20, width=120, height=40)
        button["children"] = inside
        self.controls(button)

    def test_clicking_the_icon_inside_a_delete_button_asks(self):
        self._delete_with_inside(inner_role="image")
        receipt = self.click(x=36, y=34)
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertIn("delete", receipt["approval"]["reason"].lower())
        self.assertEqual(self.backend.window(self.window).clicks, [])

    def test_clicking_the_caption_inside_a_delete_button_asks(self):
        self._delete_with_inside(inner_role="text")
        receipt = self.click(x=40, y=34)
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertIn("delete", receipt["approval"]["reason"].lower())

    def test_an_icon_inside_a_caption_inside_a_button_asks(self):
        self._delete_with_inside(inner_role="text", nested=True)
        receipt = self.click(x=34, y=32)
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)

    def test_the_caption_of_ok_in_a_destructive_dialog_asks(self):
        # The same defect on the affirmative side: clicking the word "OK" inside the
        # button is clicking the button.
        button = self.button("OK", x=300, y=500, width=90, height=30)
        button["children"] = [{"role": "text", "name": "OK", "automation_id": "",
                               "rect": {"left": 320, "top": 508, "width": 24,
                                        "height": 14},
                               "enabled": True, "visible": True, "patterns": [],
                               "children": []}]
        self.controls(self.dialog("Delete this project? This cannot be undone.", button))
        receipt = self.click(x=325, y=512)
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertIn("delete", receipt["approval"]["reason"].lower())

    def test_a_click_on_the_blank_part_of_the_same_button_grades_the_same(self):
        self._delete_with_inside(inner_role="image")
        blank = self.click(x=120, y=50)
        inside = self.click(x=36, y=34)
        self.assertEqual(blank["status"], Status.APPROVAL_REQUIRED, blank)
        self.assertEqual(inside["status"], Status.APPROVAL_REQUIRED, inside)
        self.assertEqual(blank["gui"]["control"], inside["gui"]["control"])


class TestAControlThatSaysNothingIsNotIdentified(GuiCase):
    def test_a_control_with_no_role_no_name_and_no_id_is_unidentified(self):
        # It used to come back identified=True with the reason "custom '' is an
        # ordinary control", which executed with no approval.
        self.controls({"role": "", "name": "", "automation_id": "",
                       "rect": {"left": 0, "top": 0, "width": 200, "height": 60},
                       "enabled": True, "visible": True, "patterns": [], "children": []})
        receipt = self.click(x=40, y=40)
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertFalse(receipt["gui"]["identified"], receipt["gui"])
        self.assertIn("no role", receipt["gui"]["reason"])


class TestAnOrdinaryControlStaysUsable(GuiCase):
    def test_clicking_an_ordinary_button_does_not_ask(self):
        self.controls(self.button("Save"), self.button("Cancel", x=160))
        receipt = self.click(x=40, y=40)
        self.assertEqual(receipt["status"], Status.VERIFIED_SUCCESS, receipt)
        self.assertFalse(receipt["approval"]["required"], receipt["approval"])
        self.assertFalse(receipt["gui"]["destructive"], receipt["gui"])

    def test_typing_still_works_without_an_approval_beyond_its_own(self):
        # Typing is destructive by grade already, so it asks once; the GUI
        # classification must not turn that into something else.
        self.controls({"role": "edit", "name": "Notes", "automation_id": "Notes",
                       "rect": {"left": 0, "top": 100, "width": 400, "height": 200},
                       "enabled": True, "visible": True, "patterns": ["value"],
                       "children": []})
        params = {"text": "hello", "window": self.window}
        asked = self.agent.request_approval("text.type", params)
        self.assertTrue(self.agent.policy.grant_approval(asked["token"]))
        receipt = self.agent.execute("text.type", params, approval_token=asked["token"])
        self.assertEqual(receipt["status"], Status.VERIFIED_SUCCESS, receipt)

    def test_a_disabled_delete_button_does_nothing_and_does_not_ask(self):
        # A disabled control cannot be activated, so it is not a destructive action;
        # asking for it would teach the owner to approve without reading.
        self.controls(self.button("Delete", enabled=False))
        receipt = self.click()
        self.assertEqual(receipt["status"], Status.VERIFIED_SUCCESS, receipt)
        self.assertIn("disabled", receipt["gui"]["reason"])


class TestTheKeyboardIsJudgedByWhatHasTheFocus(GuiCase):
    def test_enter_on_a_destructive_confirmation_dialog_requires_approval(self):
        self.controls(self.dialog(
            "Delete this project? This cannot be undone.",
            self.button("OK", x=300, y=500, focused=True),
            self.button("Cancel", x=440, y=500)))
        receipt = self.press("Enter")
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertIn("delete", receipt["approval"]["reason"].lower())
        self.assertEqual(self.backend.window(self.window).keys, [],
                         "Enter reached the dialog before the owner said yes")

    def test_space_on_a_destructive_button_requires_approval(self):
        self.controls(self.button("Delete", focused=True))
        receipt = self.press(" ")
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)

    def test_enter_in_a_harmless_dialog_does_not_ask(self):
        # "OK" is only dangerous in a dialog about something dangerous. The dialog has
        # no default button, so the focused button is the only control Enter could
        # reach, and the layer names it rather than asking.
        self.controls(self.dialog("Choose a colour for the chart.",
                                  self.button("OK", x=300, y=500, focused=True)))
        receipt = self.press("Enter")
        self.assertEqual(receipt["status"], Status.VERIFIED_SUCCESS, receipt)
        # No default button, so Enter falls back to IDOK - which is this OK button.
        self.assertEqual(receipt["gui"]["enter"]["kind"], "dialog_default")
        self.assertEqual(receipt["gui"]["enter"]["source"], "idok")

    def test_shift_delete_is_destructive_without_a_dialog(self):
        self.controls(self.button("Save", focused=True))
        receipt = self.press("Delete", modifiers=["shift"])
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertIn("deletes", receipt["approval"]["reason"].lower())

    def test_ordinary_typing_and_navigation_do_not_ask(self):
        self.controls({"role": "edit", "name": "Search", "automation_id": "Search",
                       "rect": {"left": 0, "top": 0, "width": 400, "height": 40},
                       "enabled": True, "visible": True, "patterns": ["value"],
                       "focused": True, "children": []})
        for key in ("a", "Tab", "Down"):
            receipt = self.press(key)
            self.assertEqual(receipt["status"], Status.VERIFIED_SUCCESS,
                             f"{key}: {receipt}")


class TestAnUnidentifiedTargetFailsClosed(GuiCase):
    def test_a_window_nothing_can_see_inside_asks_before_a_click(self):
        # A program that draws its own interface: UI Automation sees a canvas, Win32
        # sees no children. Nothing can say what is under the point, so the click
        # asks rather than being assumed harmless.
        self.backend.add_gui(self.window, [])
        receipt = self.click()
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertFalse(receipt["gui"]["identified"], receipt["gui"])
        self.assertEqual(receipt["gui"]["source"], "none")
        # Which of the six answers it gave is part of the receipt, not just "asked".
        self.assertIn(receipt["gui"]["kind"], ("no_accessibility", "root_only"),
                      receipt["gui"])

    def test_a_click_outside_every_control_asks(self):
        self.controls(self.button("Save", x=0, y=0, width=50, height=20))
        receipt = self.click(x=400, y=400)
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertFalse(receipt["gui"]["identified"], receipt["gui"])

    def test_enter_with_nothing_identifiable_under_the_focus_asks(self):
        self.backend.add_gui(self.window, [])
        receipt = self.press("Enter")
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)

        # The join between a refusing backend and the decision. enter_target raises for
        # a window that does not exist; the agent has to keep that refusal as a refusal
        # - an unavailable observation, which asks - rather than letting it escape or
        # reading it as "nothing dangerous here". Deleting the catch in
        # WindowsHostAgent._enter_observation fails this.
        from core.host.errors import TargetNotFound

        # A window with buttons, so the layer does ask, and a backend that refuses to
        # answer - the shape of a window that vanished between the two calls.
        self.controls(self.button("Save"), self.button("Delete"))
        real = self.backend.enter_target

        def refusing(handle, *, buttons_present=False):
            raise TargetNotFound(f"there is no window with handle {handle}")

        self.backend.enter_target = refusing
        try:
            refused = self.press("Enter")
        finally:
            self.backend.enter_target = real
        self.assertEqual(refused["status"], Status.APPROVAL_REQUIRED, refused)
        self.assertTrue(refused["gui"]["enter"]["asks"], refused["gui"]["enter"])
        self.assertIn("could not be asked for", refused["gui"]["enter"]["reason"],
                      refused["gui"]["enter"])
        self.assertIn("no window with handle", refused["gui"]["enter"]["reason"],
                      refused["gui"]["enter"])

    def test_an_inspection_failure_is_not_a_silent_downgrade(self):
        # The backend says it cannot inspect. The classification must not read that
        # as "no controls, therefore nothing dangerous".
        class _Blind:
            """The same desktop, whose inspection fails the way a hung provider does."""

            def __init__(self, backend):
                self._backend = backend

            def gui_tree(self, handle):
                return {"available": False, "reason": "the provider hung",
                        "nodes": [], "source": "none"}

            def __getattr__(self, name):
                return getattr(self._backend, name)

        agent = WindowsHostAgent(
            _Blind(self.backend),
            HostPolicy(path_policy=PathPolicy(roots=[str(self.root)]), gate=self.gate),
            evidence_dir=self.root / "evidence2")
        receipt = agent.execute("mouse.click", {"x": 40, "y": 40})
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertIn("provider hung", receipt["gui"]["reason"])


class TestAnApprovalIsBoundToTheControlItNames(GuiCase):
    def test_an_approval_for_one_control_cannot_be_reused_for_another(self):
        # The dangerous direction: the owner is asked about an ordinary control and
        # says yes, and by the time the click runs the same point holds "Delete".
        self.controls(self.button("Keep", x=0, y=0, width=100, height=40))
        asked = self.agent.request_approval("mouse.click", {"x": 40, "y": 20})
        self.assertIn("keep", asked["summary"].lower())
        self.controls(self.button("Delete", x=0, y=0, width=100, height=40))
        self.assertTrue(self.agent.policy.grant_approval(asked["token"]))
        receipt = self.agent.execute("mouse.click", {"x": 40, "y": 20},
                                     approval_token=asked["token"])
        self.assertEqual(receipt["status"], Status.DENIED, receipt)
        self.assertIn("does not cover this action",
                      (receipt["error"] or {}).get("message", ""))
        self.assertEqual(self.backend.window(self.window).clicks, [])

    def test_an_approval_for_one_window_cannot_be_reused_for_another(self):
        self.controls(self.button("Delete"))
        asked = self.agent.request_approval("mouse.click", {"x": 40, "y": 40})
        self.assertIn(str(self.window), asked["summary"])
        # The approved window closes, and another application takes its place under
        # the same point.
        other = self.backend.add_window("Another Project")
        self.backend.move_window(other, 0, 0, 800, 600)
        self.backend.close_window(self.window)
        self.backend._focus = other
        self.assertTrue(self.agent.policy.grant_approval(asked["token"]))
        receipt = self.agent.execute("mouse.click", {"x": 40, "y": 40},
                                     approval_token=asked["token"])
        self.assertEqual(receipt["status"], Status.DENIED, receipt)

    def test_changing_the_control_after_approval_invalidates_it(self):
        # The approval is granted, and then the control under the point is replaced
        # before the click. The re-read refuses even though the digest was fine at
        # the moment it was minted.
        self.controls(self.button("Delete", x=0, y=0, width=100, height=40))
        asked = self.agent.request_approval("mouse.click", {"x": 40, "y": 20})
        self.assertTrue(self.agent.policy.grant_approval(asked["token"]))

        class _Swapping:
            """The first gui_tree read is the approved control, the next is another."""

            def __init__(self, backend):
                self._backend = backend
                self.reads = 0

            def gui_tree(self, handle):
                self.reads += 1
                if self.reads == 1:
                    return self._backend.gui_tree(handle)
                return {"available": True, "reason": "", "source": "simulated",
                        "nodes": [{"role": "button", "name": "Keep",
                                   "automation_id": "",
                                   "rect": {"left": 0, "top": 0, "width": 100,
                                            "height": 40},
                                   "enabled": True, "visible": True,
                                   "patterns": [], "children": []}]}

            def __getattr__(self, name):
                return getattr(self._backend, name)

        swapping = _Swapping(self.backend)
        window = self.window
        agent = WindowsHostAgent(
            swapping,
            HostPolicy(path_policy=PathPolicy(roots=[str(self.root)]), gate=self.gate),
            evidence_dir=self.root / "evidence3")
        receipt = agent.execute("mouse.click", {"x": 40, "y": 20},
                                approval_token=asked["token"])
        self.assertIn(receipt["status"], (Status.FAILED, Status.DENIED), receipt)
        self.assertEqual(swapping.window(window).clicks, [])


class TestTheShellProtectionStillWorks(GuiCase):
    def test_a_click_into_a_terminal_still_asks(self):
        pid = self.backend.add_process("conemu64.exe", executable="conemu64.exe")
        handle = self.backend.add_window("C:\\\\src", class_name="VirtualConsole",
                                        process_id=pid)
        self.backend.move_window(handle, 0, 0, 800, 600)
        receipt = self.click(x=40, y=40)
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertIn("shell", receipt["approval"]["reason"].lower())

    def test_a_key_press_into_a_terminal_still_asks(self):
        pid = self.backend.add_process("conemu64.exe", executable="conemu64.exe")
        handle = self.backend.add_window("C:\\\\src", class_name="VirtualConsole",
                                        process_id=pid)
        receipt = self.agent.execute("key.press", {"key": "a", "window": handle})
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)


class TestTheClassificationItself(unittest.TestCase):
    """The judgement, without a desktop: one function, read directly."""

    def test_a_name_that_says_delete_is_destructive(self):
        target = gui.classify({"role": "button", "name": "&Delete", "rect": {}})
        self.assertTrue(target.destructive)
        self.assertIn("delete", target.reason)

    def test_the_automation_id_counts_when_the_name_is_translated(self):
        target = gui.classify({"role": "button", "name": "Löschen",
                               "automation_id": "DeleteButton", "rect": {}})
        self.assertTrue(target.destructive)

    def test_an_affirmative_button_is_judged_by_its_dialog(self):
        harmless = gui.classify({"role": "button", "name": "OK", "rect": {}},
                                dialog_text="Choose a colour")
        self.assertFalse(harmless.destructive)
        destructive = gui.classify({"role": "button", "name": "OK", "rect": {}},
                                   dialog_text="Delete this project? Cannot be undone.")
        self.assertTrue(destructive.destructive)
        self.assertIn("delete", destructive.reason)

    def test_an_edit_is_not_an_activation(self):
        target = gui.classify({"role": "edit", "name": "Delete", "rect": {}})
        self.assertFalse(target.destructive)
        self.assertIn("not an activation", target.reason)

    def test_a_shortcut_that_deletes_needs_no_dialog_to_be_destructive(self):
        target = gui.classify_key("Delete", ["shift"])
        self.assertTrue(target.destructive)

    def test_an_unidentified_control_is_dangerous(self):
        target = gui.classify(None)
        self.assertFalse(target.identified)
        self.assertTrue(target.destructive)

    def test_the_smallest_control_under_the_point_wins(self):
        nodes = [{"role": "window", "name": "w", "rect": {"left": 0, "top": 0,
                                                          "width": 800, "height": 600},
                  "children": [{"role": "button", "name": "Delete",
                                "rect": {"left": 10, "top": 10, "width": 50,
                                         "height": 20}}]}]
        found = gui.element_under_point(nodes, 20, 15)
        self.assertEqual(found["name"], "Delete")
        self.assertEqual(gui.element_under_point(nodes, 700, 500)["name"], "w")


class TestTheSixAnswersAreKeptApart(GuiCase):
    """A window with no controls is not a safe place; it is an unreadable one."""

    def _root_only_tree(self):
        # The shape the Windows backend returns for a program that draws its own
        # interface: the window node from ElementFromHandle, and no children.
        self.backend.add_gui(self.window, [{
            "role": "window", "name": "Project Manager", "automation_id": "",
            "rect": {"left": 0, "top": 0, "width": 800, "height": 600},
            "enabled": True, "visible": True, "patterns": [], "children": []}])

    def test_a_root_only_tree_asks(self):
        self._root_only_tree()
        receipt = self.click(x=400, y=300)
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertEqual(receipt["gui"]["kind"], "root_only", receipt["gui"])
        self.assertFalse(receipt["gui"]["identified"], receipt["gui"])

    def test_a_click_inside_a_custom_drawn_application_asks(self):
        # No controls at all: the same case, from the tree the backend reports.
        self.backend.add_gui(self.window, [])
        receipt = self.click(x=100, y=100)
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertIn(receipt["gui"]["kind"], ("no_accessibility", "root_only"))

    def test_an_empty_tree_is_no_accessibility(self):
        target = gui.classify_click_at([], 10, 10)
        self.assertEqual(target.kind, gui.NO_ACCESSIBILITY)
        self.assertTrue(target.destructive)

    def test_a_click_outside_every_control_is_unidentified(self):
        self.controls(self.button("Save", x=0, y=0, width=50, height=20))
        target = gui.classify_click_at(self.backend.gui_tree(self.window)["nodes"],
                                       500, 500)
        self.assertEqual(target.kind, gui.UNIDENTIFIED)

    def test_an_inspection_failure_asks_with_the_reason_in_the_receipt(self):
        target = gui.classify_click_at([], 10, 10, available=False,
                                       reason="the provider hung")
        self.assertEqual(target.kind, gui.NO_ACCESSIBILITY)
        self.assertIn("provider hung", target.reason)

    def test_an_identified_ordinary_control_is_safe(self):
        target = gui.classify_click_at(
            [{"role": "button", "name": "Save", "rect": {"left": 0, "top": 0,
                                                         "width": 40, "height": 20},
              "children": []}], 5, 5)
        self.assertEqual(target.kind, gui.IDENTIFIED_SAFE)
        self.assertFalse(target.destructive)

    def test_an_identified_destructive_control_asks(self):
        target = gui.classify_click_at(
            [{"role": "button", "name": "Delete", "rect": {"left": 0, "top": 0,
                                                           "width": 40, "height": 20},
              "children": []}], 5, 5)
        self.assertEqual(target.kind, gui.IDENTIFIED_DESTRUCTIVE)
        self.assertTrue(target.destructive)

    def test_a_document_area_is_non_interactive_not_unreadable(self):
        target = gui.classify_click_at(
            [{"role": "window", "name": "Editor", "rect": {"left": 0, "top": 0,
                                                           "width": 400,
                                                           "height": 300},
              "children": [{"role": "document", "name": "page",
                            "rect": {"left": 0, "top": 0, "width": 400,
                                     "height": 300}, "children": []}]}], 50, 50)
        self.assertEqual(target.kind, gui.NON_INTERACTIVE)
        self.assertFalse(target.destructive)


class TestTheDeleteKeyKnowsWhatItWouldDelete(GuiCase):
    def test_delete_on_a_selected_file_asks(self):
        self.controls({"role": "listitem", "name": "report.pdf", "automation_id": "",
                       "rect": {"left": 0, "top": 0, "width": 300, "height": 20},
                       "enabled": True, "visible": True, "patterns": ["selection_item"],
                       "focused": True, "children": []})
        receipt = self.press("Delete")
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertEqual(receipt["gui"]["kind"], "identified_destructive", receipt["gui"])

    def test_delete_in_a_text_editor_does_not_ask(self):
        self.controls({"role": "edit", "name": "Body", "automation_id": "Body",
                       "rect": {"left": 0, "top": 0, "width": 400, "height": 300},
                       "enabled": True, "visible": True, "patterns": ["value"],
                       "focused": True, "children": []})
        receipt = self.press("Delete")
        self.assertEqual(receipt["status"], Status.VERIFIED_SUCCESS, receipt)
        self.assertEqual(receipt["gui"]["kind"], "non_interactive", receipt["gui"])

    def test_delete_on_a_selected_row_asks(self):
        self.controls({"role": "dataitem", "name": "Order 1042", "automation_id": "",
                       "rect": {"left": 0, "top": 0, "width": 300, "height": 20},
                       "enabled": True, "visible": True, "patterns": [],
                       "focused": True, "children": []})
        receipt = self.press("Delete")
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)

    def test_an_unknown_focused_control_asks(self):
        self.controls({"role": "custom", "name": "canvas widget", "automation_id": "",
                       "rect": {"left": 0, "top": 0, "width": 100, "height": 100},
                       "enabled": True, "visible": True, "patterns": [],
                       "focused": True, "children": []})
        receipt = self.press("Delete")
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertEqual(receipt["gui"]["kind"], "unidentified", receipt["gui"])

    def test_delete_with_no_focus_at_all_asks(self):
        self.backend.add_gui(self.window, [])
        receipt = self.press("Delete")
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)

    def test_space_on_a_focused_button_does_not_ask_and_enter_does(self):
        # Space activates the focused button, and that is a fact about the control.
        # Enter falls back to IDOK when there is no default, and this window has no OK
        # button, so there is nothing to name and the layer asks rather than assuming
        # the focused button is what Enter would press.
        self.controls(self.button("Save", focused=True))
        space = self.press("space")
        self.assertEqual(space["status"], Status.VERIFIED_SUCCESS, space)
        enter = self.press("Enter")
        self.assertEqual(enter["status"], Status.APPROVAL_REQUIRED, enter)


class TestTheWindowsFocusIsReadFromTheApi(unittest.TestCase):
    """The wiring around GetFocusedElement, against a stand-in for the API.

    These prove the plumbing and the decisions around it. They do not prove that real
    UI Automation returns what a mock returns; that is Windows-runner and laptop
    evidence, and the document says so.
    """

    class _Element:
        CurrentControlType = 50000
        CurrentName = "Delete"
        CurrentAutomationId = "btnDelete"
        CurrentIsEnabled = True
        CurrentIsOffscreen = False
        CurrentHasKeyboardFocus = True
        CurrentNativeWindowHandle = 4096

        class _Box:
            left, top, right, bottom = 10, 10, 90, 40

        CurrentBoundingRectangle = _Box()

        def GetCurrentPropertyValue(self, _property_id):
            return False

    class _Automation:
        def __init__(self, element=None, error=None):
            self._element = element
            self._error = error

        def GetFocusedElement(self):
            if self._error:
                raise self._error
            return self._element

    def _with_automation(self, automation):
        from core.host import uia

        original_available, original_automation = uia.available_reason, uia._automation
        uia.available_reason = lambda: None
        uia._automation = lambda: automation
        self.addCleanup(setattr, uia, "available_reason", original_available)
        self.addCleanup(setattr, uia, "_automation", original_automation)
        return uia

    def test_the_focused_element_comes_back_with_its_metadata(self):
        uia = self._with_automation(self._Automation(self._Element()))
        found = uia.focused()
        self.assertTrue(found["available"], found)
        self.assertEqual(found["element"]["name"], "Delete")
        self.assertEqual(found["element"]["role"], "button")
        self.assertEqual(found["element"]["automation_id"], "btnDelete")
        self.assertEqual(found["window_handle"], 4096)
        self.assertTrue(found["element"]["focused"])

    def test_no_focused_element_is_an_answer_not_a_failure(self):
        uia = self._with_automation(self._Automation(None))
        found = uia.focused()
        self.assertTrue(found["available"])
        self.assertIsNone(found["element"])

    def test_a_provider_failure_is_reported_rather_than_hidden(self):
        uia = self._with_automation(self._Automation(error=RuntimeError("the provider hung")))
        found = uia.focused()
        self.assertFalse(found["available"])
        self.assertIn("provider hung", found["reason"])

    def test_a_stale_element_is_reported_as_stale(self):
        class _Stale(self._Element):
            @property
            def CurrentName(self):
                raise RuntimeError("the element is no longer available")

        uia = self._with_automation(self._Automation(_Stale()))
        found = uia.focused()
        self.assertFalse(found["available"])
        self.assertIn("stale", found["reason"])

    def test_a_focused_element_in_another_window_is_not_attached(self):
        from core.host import win32

        uia = self._with_automation(self._Automation(self._Element()))
        original = win32.uia.focused
        win32.uia.focused = uia.focused
        self.addCleanup(setattr, win32.uia, "focused", original)
        tree = {"available": True, "nodes": [{"role": "window", "name": "Mine",
                                              "automation_id": "", "children": []}],
                "source": "uia"}
        win32._mark_focus(tree, 8192)  # the element says 4096
        self.assertIsNone(tree["focus"]["element"])
        self.assertTrue(tree["focus"].get("elsewhere"))
        self.assertFalse(tree["nodes"][0].get("focused"))

    def test_the_focused_node_is_marked_when_it_belongs_to_the_window(self):
        from core.host import win32

        uia = self._with_automation(self._Automation(self._Element()))
        original = win32.uia.focused
        win32.uia.focused = uia.focused
        self.addCleanup(setattr, win32.uia, "focused", original)
        tree = {"available": True, "source": "uia", "nodes": [
            {"role": "window", "name": "Mine", "automation_id": "", "children": [
                {"role": "button", "name": "Delete", "automation_id": "btnDelete",
                 "children": []}]}]}
        win32._mark_focus(tree, 4096)
        self.assertTrue(tree["nodes"][0]["children"][0]["focused"])

    def test_a_focused_destructive_button_and_an_ordinary_one_are_graded_differently(self):
        destructive = gui.classify_key("Enter", focused={
            "role": "button", "name": "Delete", "rect": {"left": 0, "top": 0,
                                                          "width": 10, "height": 10}})
        ordinary = gui.classify_key("Enter", focused={
            "role": "button", "name": "Save", "rect": {"left": 0, "top": 0,
                                                       "width": 10, "height": 10}})
        self.assertTrue(destructive.destructive)
        self.assertFalse(ordinary.destructive)


class TestAnApprovalCoversTheDialogNotJustTheButton(GuiCase):
    """A button keeps its name, role, id and box while the dialog's meaning changes."""

    def _ok_button(self, *, x: int = 300, y: int = 500, focused: bool = False):
        return self.button("OK", x=x, y=y, focused=focused)

    def _dialog_with(self, text: str, title: str = "Confirm"):
        self.controls(self.dialog(text, self._ok_button(focused=True), title=title))

    def _ask_then(self, change):
        asked = self.agent.request_approval("key.press", {"key": "Enter",
                                                          "window": self.window})
        change()
        self.assertTrue(self.agent.policy.grant_approval(asked["token"]))
        return self.agent.execute("key.press", {"key": "Enter", "window": self.window},
                                  approval_token=asked["token"])

    def test_an_ordinary_ok_does_not_authorise_a_destructive_confirmation(self):
        self._dialog_with("Choose a colour for the chart.")
        receipt = self._ask_then(lambda: self._dialog_with(
            "Delete this project? This cannot be undone."))
        self.assertEqual(receipt["status"], Status.DENIED, receipt)
        self.assertEqual(self.backend.window(self.window).keys, [])

    def test_a_dialog_title_change_invalidates_the_approval(self):
        # The dialog a control sits in is part of what an approval covers. The title
        # changes and the body does not: the owner approved Enter in one dialog, and it
        # must not carry to another. This expectation was briefly changed to VERIFIED
        # SUCCESS to match a bug that dropped the dialog context from the target; the
        # context is carried now, so the refusal is back.
        self._dialog_with("Delete this project? This cannot be undone.",
                          title="Preferences")
        receipt = self._ask_then(lambda: self._dialog_with(
            "Delete this project? This cannot be undone.", title="Delete project"))
        self.assertEqual(receipt["status"], Status.DENIED, receipt)

    def test_a_destructive_text_change_invalidates_the_approval(self):
        self._dialog_with("Delete project? This cannot be undone.")
        receipt = self._ask_then(lambda: self._dialog_with(
            "Delete project and all its files? This cannot be undone."))
        self.assertEqual(receipt["status"], Status.DENIED, receipt)

    def test_the_same_dialog_and_control_keep_the_approval_valid(self):
        self._dialog_with("Delete project? This cannot be undone.")
        receipt = self._ask_then(lambda: None)
        self.assertEqual(receipt["status"], Status.VERIFIED_SUCCESS, receipt)
        self.assertEqual(len(self.backend.window(self.window).keys), 1)

    def test_the_receipt_keeps_the_context_digest_and_not_the_dialog_text(self):
        self._dialog_with("Delete this project? This cannot be undone.")
        receipt = self.press("Enter")
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertIn("ctx=", receipt["gui"]["control"])
        self.assertNotIn("cannot be undone", str(receipt.get("gui", {})))
        self.assertNotIn("cannot be undone", str(receipt.get("approval", {})))

    def test_the_digest_covers_the_operation_and_the_grade(self):
        first = gui.context_digest(window_title="w", dialog_text="d", control="c",
                                   kind=gui.IDENTIFIED_SAFE, destructive=False,
                                   operation="mouse.click")
        second = gui.context_digest(window_title="w", dialog_text="d", control="c",
                                    kind=gui.IDENTIFIED_DESTRUCTIVE, destructive=True,
                                    operation="mouse.click")
        third = gui.context_digest(window_title="w", dialog_text="d", control="c",
                                   kind=gui.IDENTIFIED_SAFE, destructive=False,
                                   operation="key.press")
        self.assertNotEqual(first, second)
        self.assertNotEqual(first, third)


class TestAKeyCarriesTheKindOfTheControlItWouldActivate(unittest.TestCase):
    """The receipt says what was decided, and the decision reads the same word."""

    def _focused(self, name: str, role: str = "button"):
        return {"role": role, "name": name, "automation_id": "",
                "rect": {"left": 0, "top": 0, "width": 60, "height": 24}}

    def test_enter_on_an_identified_control_carries_that_controls_kind(self):
        for name, kind in (("Save", gui.IDENTIFIED_SAFE),
                           ("Delete", gui.IDENTIFIED_DESTRUCTIVE)):
            key = gui.classify_key("Enter", focused=self._focused(name))
            click = gui.classify(self._focused(name), operation="key.press")
            self.assertEqual(key.kind, kind, name)
            self.assertEqual(key.kind, click.kind, name)

    def test_the_key_and_the_click_agree_on_whether_it_asks(self):
        safe = gui.classify_key("Enter", focused=self._focused("Save"))
        destructive = gui.classify_key("Enter", focused=self._focused("Delete"))
        self.assertFalse(safe.asks)
        self.assertTrue(destructive.asks)

    def test_a_key_digest_folds_in_the_operation_like_a_click_does(self):
        # The kind in the digest must be the kind in the receipt, and the operation
        # must be the real one rather than an empty string.
        key = gui.classify_key("Enter", focused=self._focused("Save"),
                               operation="key.press")
        expected = gui.context_digest(window_title="", dialog_text="", dialog="",
                                      control=gui.control_identity(self._focused("Save")),
                                      kind=gui.IDENTIFIED_SAFE, destructive=False,
                                      operation="key.press", selection="0")
        self.assertIn(f"ctx={expected}", key.control)
        click = gui.classify(self._focused("Save"), operation="mouse.click")
        self.assertNotEqual(key.control, click.control)

    def test_an_unidentified_focus_is_recorded_as_unidentified(self):
        key = gui.classify_key("Enter", focused=None)
        self.assertEqual(key.kind, gui.UNIDENTIFIED)
        self.assertTrue(key.asks)


class TestASequenceIsJudgedAsASequence(GuiCase):
    """Ctrl+A then Delete is one action, not two keys."""

    def _list(self, *, role: str = "listitem", name: str = "report.pdf"):
        self.controls({"role": role, "name": name, "automation_id": "",
                       "rect": {"left": 0, "top": 0, "width": 400, "height": 200},
                       "enabled": True, "visible": True, "patterns": [],
                       "focused": True, "children": []})

    def _press(self, key: str, modifiers=()):
        return self.agent.execute("key.press", {"key": key,
                                                "modifiers": list(modifiers),
                                                "window": self.window})

    def test_ctrl_a_then_delete_in_a_file_list_asks(self):
        self._list()
        first = self._press("a", ["ctrl"])
        self.assertEqual(first["status"], Status.VERIFIED_SUCCESS, first)
        second = self._press("Delete")
        self.assertEqual(second["status"], Status.APPROVAL_REQUIRED, second)
        self.assertIn("select-all", second["approval"]["reason"].lower())

    def test_ctrl_a_then_delete_in_a_data_grid_asks(self):
        self._list(role="dataitem", name="Order 1042")
        self._press("a", ["ctrl"])
        receipt = self._press("Delete")
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)

    def test_ctrl_a_then_delete_in_a_text_editor_does_not_ask(self):
        # The case the rule must not break: select all, delete, type again.
        self.controls({"role": "edit", "name": "Body", "automation_id": "Body",
                       "rect": {"left": 0, "top": 0, "width": 400, "height": 200},
                       "enabled": True, "visible": True, "patterns": ["value"],
                       "focused": True, "children": []})
        self._press("a", ["ctrl"])
        receipt = self._press("Delete")
        self.assertEqual(receipt["status"], Status.VERIFIED_SUCCESS, receipt)

    def test_ctrl_a_then_backspace_in_a_file_list_asks(self):
        self._list()
        self._press("a", ["ctrl"])
        receipt = self._press("Backspace")
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)

    def test_a_click_between_the_keys_clears_the_selection_state(self):
        # A document area is editing until something selects all of it.
        self.controls({"role": "document", "name": "canvas", "automation_id": "",
                       "rect": {"left": 0, "top": 0, "width": 800, "height": 600},
                       "enabled": True, "visible": True, "patterns": [],
                       "focused": True, "children": []})
        self._press("a", ["ctrl"])
        self.assertEqual(self._press("Delete")["status"], Status.APPROVAL_REQUIRED)
        # A click moves the selection, so the select-all no longer describes anything.
        self.agent.execute("mouse.click", {"x": 700, "y": 550})
        receipt = self._press("Delete")
        self.assertEqual(receipt["status"], Status.VERIFIED_SUCCESS, receipt)

    def test_changing_the_control_clears_the_selection_state(self):
        self._list()
        self._press("a", ["ctrl"])
        # Focus moves to a text field: the select-all was about the list.
        self.controls({"role": "edit", "name": "Filter", "automation_id": "Filter",
                       "rect": {"left": 0, "top": 0, "width": 400, "height": 30},
                       "enabled": True, "visible": True, "patterns": ["value"],
                       "focused": True, "children": []})
        receipt = self._press("Delete")
        self.assertEqual(receipt["status"], Status.VERIFIED_SUCCESS, receipt)

    def test_a_stale_selection_state_is_not_believed(self):
        from core.host import gui

        state = gui.next_key_state(None, "a", ["ctrl"], window=1, control="c",
                                   context="x", now=100.0)
        self.assertTrue(state.live(window=1, control="c", context="x", now=150.0))
        self.assertFalse(state.live(window=1, control="c", context="x",
                                    now=100.0 + gui.SEQUENCE_TTL_S + 1))
        self.assertFalse(state.live(window=2, control="c", context="x", now=150.0))

    def test_an_unidentifiable_focus_after_select_all_still_asks(self):
        self.backend.add_gui(self.window, [])
        self._press("a", ["ctrl"])
        receipt = self._press("Delete")
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)


class TestEnterMayActivateTheDefaultButton(GuiCase):
    """The focused control is not always the control Enter activates.

    The default button comes from the dialog manager, not from a flag on a node: the
    simulated desktop declares what ``DM_GETDEFID`` would answer, exactly as the
    Windows backend reports it, so these tests exercise the same decision path the
    real one does.

    The order matters and is the platform's: Enter presses the dialog's default button
    and Space presses the control that has the focus, so a focused push button does not
    take Enter from the default. With no default at all, Enter sends WM_COMMAND IDOK and
    the OK button is the target; with no OK button either, nothing is named and the
    layer asks.
    """

    def _dialog(self, *, default: str = "Delete", focus: str = "Cancel",
                default_identifiable: bool = True, dialog: bool = True,
                conflict: bool = False, declare: bool = True):
        buttons = [self.button("Cancel", x=200, y=500, focused=focus == "Cancel"),
                   self.button(default, x=320, y=500, focused=focus == default)]
        extra = []
        if focus == "edit":
            extra.append(self.button("Notes", x=20, y=100, role="edit", focused=True))
        handle = self.controls(self.dialog("Delete this project? This cannot be undone.",
                                           *(buttons + extra)))
        named = next(button for button in buttons if button["name"] == default)
        if declare:
            self.backend.set_enter_target(
                handle, default=named if default_identifiable else None,
                dialog=dialog, conflict=conflict)
        return handle

    def _enter(self):
        return self.agent.execute("key.press", {"key": "Enter", "window": self.window})

    def _space(self):
        return self.agent.execute("key.press", {"key": "space", "window": self.window})

    # The matrix Microsoft's dialog keyboard interface implies, one test per row, plus
    # the safety consequence. Enter activates the default button; Space activates the
    # control that has the focus. Focus on Cancel is not a promise that Enter is safe.

    def test_matrix_enter_with_default_ok_names_ok(self):
        self._dialog(default="OK", focus="Cancel")
        receipt = self._enter()
        self.assertEqual(receipt["gui"]["enter"]["kind"], "dialog_default", receipt)
        self.assertIn("ok", receipt["gui"]["enter"]["effective"].lower())

    def test_matrix_space_with_default_ok_names_cancel(self):
        self._dialog(default="OK", focus="Cancel")
        receipt = self._space()
        self.assertEqual(receipt["status"], Status.VERIFIED_SUCCESS, receipt)
        self.assertIn("cancel", receipt["gui"]["reason"].lower(),
                      "the reason names the control Space would press")

    def test_matrix_enter_with_default_cancel_names_cancel(self):
        self._dialog(default="Cancel", focus="Cancel")
        receipt = self._enter()
        self.assertEqual(receipt["gui"]["enter"]["kind"], "dialog_default", receipt)
        self.assertIn("cancel", receipt["gui"]["enter"]["effective"].lower())

    def test_matrix_space_with_default_cancel_names_cancel(self):
        self._dialog(default="Cancel", focus="Cancel")
        receipt = self._space()
        self.assertEqual(receipt["status"], Status.VERIFIED_SUCCESS, receipt)

    def test_a_default_that_moves_after_the_approval_is_refused(self):
        # Time of check against time of use: the owner approved Enter on a dialog whose
        # default was OK. The default moves to Delete before the key is sent, so the
        # WM_COMMAND Enter would send is no longer the one that was analysed, and the
        # action is refused rather than executed on the stale decision.
        self._dialog(default="OK", focus="Cancel")
        asked = self.agent.request_approval("key.press", {"key": "Enter",
                                                          "window": self.window})
        self._dialog(default="Delete", focus="Cancel")
        self.assertTrue(self.agent.policy.grant_approval(asked["token"]))
        receipt = self.agent.execute("key.press", {"key": "Enter", "window": self.window},
                                     approval_token=asked["token"])
        self.assertEqual(receipt["status"], Status.DENIED, receipt)
        message = str(receipt["error"]["message"]).lower()
        self.assertTrue("approval" in message or "command" in message, message)
        self.assertEqual(self.backend.window(self.window).keys, [],
                         "the key was sent after the default moved")

    def test_a_destructive_dialog_with_no_default_still_asks(self):
        # No default button, so Enter falls back to IDOK. The action behind IDOK is
        # "confirm this destructive dialog", which is what the classification and the
        # approval follow - not the caption of the button the focus happens to be on.
        self._dialog(default="OK", focus="Cancel", declare=False)
        self.backend.set_enter_target(self.window, default=None, dialog=True)
        receipt = self._enter()
        self.assertEqual(receipt["gui"]["enter"]["kind"], "dialog_default", receipt)
        self.assertEqual(receipt["gui"]["enter"]["source"], "idok")
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertEqual(self.backend.window(self.window).keys, [],
                         "Enter reached the dialog before the owner said yes")

    def test_a_destructive_default_asks_even_with_cancel_focused(self):
        # The most dangerous row: the owner is looking at Cancel and Enter presses
        # Delete. Prediction, classification and approval all follow the action that
        # will really happen, not the control the focus happens to be on.
        self._dialog(default="Delete", focus="Cancel")
        receipt = self._enter()
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertEqual(receipt["gui"]["enter"]["kind"], "dialog_default")
        self.assertIn("delete", receipt["gui"]["enter"]["effective"].lower())
        self.assertEqual(self.backend.window(self.window).keys, [],
                         "Enter reached the dialog before the owner said yes")

    def test_focus_in_a_text_field_with_a_destructive_default_asks(self):
        # The focus does not take Enter, so the dialog's default is what it presses -
        # and that default deletes.
        self._dialog(default="Delete", focus="edit")
        receipt = self._enter()
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertIn("default", receipt["approval"]["reason"].lower())
        self.assertEqual(receipt["gui"]["enter"]["kind"], "dialog_default")
        self.assertIn("delete", receipt["gui"]["enter"]["effective"])

    def test_a_destructive_default_is_what_enter_presses_even_with_cancel_focused(self):
        # The rule this replaces said a focused push button is what Enter presses, and
        # the case it was built on was this one: Cancel focused, Delete the default. The
        # native suite showed what Windows really does - with Cancel focused and OK the
        # default, a real Enter activated OK - so Enter presses the default here too, and
        # a destructive default is exactly the case that must ask.
        self._dialog(default="Delete", focus="Cancel")
        receipt = self._enter()
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        enter = receipt["gui"]["enter"]
        self.assertEqual(enter["kind"], "dialog_default")
        self.assertIn("delete", enter["effective"])
        self.assertIn("cancel", enter["focused"])

    def test_a_focused_disabled_button_does_not_take_enter(self):
        buttons = [self.button("Cancel", x=200, y=500, focused=True, enabled=False),
                   self.button("Delete", x=320, y=500)]
        handle = self.controls(self.dialog("Delete this project? This cannot be undone.",
                                           *buttons))
        self.backend.set_enter_target(handle, default=buttons[1], dialog=True)
        receipt = self._enter()
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertEqual(receipt["gui"]["enter"]["kind"], "dialog_default")

    def test_focus_on_an_ordinary_control_with_a_harmless_default_does_not_ask(self):
        self._dialog(default="Save", focus="edit")
        receipt = self._enter()
        self.assertEqual(receipt["status"], Status.VERIFIED_SUCCESS, receipt)
        self.assertEqual(receipt["gui"]["enter"]["kind"], "dialog_default")

    def test_a_dialog_with_buttons_and_no_default_asks(self):
        # The focus is not a button, buttons exist, and the dialog manager names no
        # default. Nothing says what Enter does there, and that must not pass.
        self._dialog(default="Delete", focus="edit", default_identifiable=False)
        receipt = self._enter()
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertIn("default", receipt["approval"]["reason"].lower())
        self.assertEqual(receipt["gui"]["enter"]["kind"], "unknown")

    def test_a_window_that_cannot_say_what_enter_does_asks(self):
        # The platform answered nothing at all: no observation was declared.
        self.controls(self.dialog(
            "Delete this project? This cannot be undone.",
            self.button("Delete", x=320, y=500),
            self.button("Cancel", x=200, y=500),
            self.button("Notes", x=20, y=100, role="pane", focused=True)))
        receipt = self._enter()
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertEqual(receipt["gui"]["enter"]["kind"], "unknown")
        self.assertTrue(receipt["gui"]["enter"]["asks"])

    def test_two_sources_that_disagree_about_the_default_ask(self):
        self._dialog(default="Delete", focus="edit", conflict=True)
        receipt = self._enter()
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertIn("disagree", receipt["gui"]["reason"].lower())

    def test_a_window_that_is_not_a_dialog_reaches_no_default(self):
        # Not a dialog: Enter reaches the focused control and no other. A text field
        # there is ordinary editing, which is the case over-blocking would break.
        self._dialog(default="Delete", focus="edit", dialog=False,
                     default_identifiable=False)
        receipt = self._enter()
        self.assertEqual(receipt["status"], Status.VERIFIED_SUCCESS, receipt)
        self.assertEqual(receipt["gui"]["enter"]["kind"], "no_activation_target")

    def test_a_window_with_no_buttons_does_not_ask(self):
        self.controls({"role": "document", "name": "page", "automation_id": "",
                       "rect": {"left": 0, "top": 0, "width": 400, "height": 300},
                       "enabled": True, "visible": True, "patterns": [],
                       "focused": True, "children": []})
        receipt = self._enter()
        self.assertEqual(receipt["status"], Status.VERIFIED_SUCCESS, receipt)

    def test_a_default_that_disappears_after_approval_is_not_what_was_approved(self):
        self._dialog(default="Delete", focus="edit")
        asked = self.agent.request_approval("key.press", {"key": "Enter",
                                                          "window": self.window})
        # The destructive default is gone by the time the owner answers: the action
        # that would run is now harmless, so policy allows it on its own - and the
        # owner's yes, given for a different target, is not what authorised this.
        self._dialog(default="Save", focus="edit")
        self.assertTrue(self.agent.policy.grant_approval(asked["token"]))
        receipt = self.agent.execute("key.press", {"key": "Enter", "window": self.window},
                                     approval_token=asked["token"])
        self.assertEqual(receipt["status"], Status.VERIFIED_SUCCESS, receipt)
        self.assertEqual(receipt["approval"]["approved_by"], "policy")
        self.assertIn("save", receipt["gui"]["control"])

    def test_a_default_that_becomes_destructive_after_approval_is_refused(self):
        self._dialog(default="Save", focus="edit")
        asked = self.agent.request_approval("key.press", {"key": "Enter",
                                                          "window": self.window})
        self._dialog(default="Delete", focus="edit")
        self.assertTrue(self.agent.policy.grant_approval(asked["token"]))
        receipt = self.agent.execute("key.press", {"key": "Enter", "window": self.window},
                                     approval_token=asked["token"])
        self.assertEqual(receipt["status"], Status.DENIED, receipt)
        self.assertEqual(self.backend.window(self.window).keys, [],
                         "Enter was sent to a target the owner never approved")

    def test_the_effective_target_is_part_of_the_receipt(self):
        self._dialog(default="Delete", focus="edit")
        receipt = self._enter()
        gui = receipt["gui"]
        self.assertIn("delete", gui["reason"].lower())
        self.assertIn("ctx=", gui["control"])
        self.assertEqual(gui["enter"]["kind"], "dialog_default")
        self.assertEqual(gui["enter"]["source"], "dm_getdefid")
        self.assertTrue(gui["enter"]["reliable"])
        # The dialog's text is never stored, only digested.
        self.assertNotIn("cannot be undone", str(gui).lower())


class TestWhatClearsTheSelectionState(GuiCase):
    """Every path that clears it, and the two that must not."""

    def _canvas(self, text: str = "canvas"):
        self.controls({"role": "document", "name": text, "automation_id": "",
                       "rect": {"left": 0, "top": 0, "width": 800, "height": 600},
                       "enabled": True, "visible": True, "patterns": [],
                       "focused": True, "children": []})

    def _press(self, key: str, modifiers=()):
        return self.agent.execute("key.press", {"key": key, "modifiers": list(modifiers),
                                                "window": self.window})

    def test_scrolling_does_not_disarm_the_sequence(self):
        self._canvas()
        self._press("a", ["ctrl"])
        self.agent.execute("mouse.scroll", {"x": 400, "y": 300, "clicks": 2})
        receipt = self._press("Delete")
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)

    def test_moving_the_pointer_does_not_disarm_the_sequence(self):
        self._canvas()
        self._press("a", ["ctrl"])
        self.agent.execute("mouse.move", {"x": 100, "y": 100})
        receipt = self._press("Delete")
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)

    def test_a_drag_clears_the_sequence(self):
        self._canvas()
        self._press("a", ["ctrl"])
        self.agent.execute("mouse.drag", {"from_x": 10, "from_y": 10,
                                          "to_x": 60, "to_y": 60})
        receipt = self._press("Delete")
        self.assertEqual(receipt["status"], Status.VERIFIED_SUCCESS, receipt)

    def test_typing_clears_the_sequence(self):
        self._canvas()
        self._press("a", ["ctrl"])
        params = {"text": "x", "window": self.window}
        asked = self.agent.request_approval("text.type", params)
        self.assertTrue(self.agent.policy.grant_approval(asked["token"]))
        self.agent.execute("text.type", params, approval_token=asked["token"])
        receipt = self._press("Delete")
        self.assertEqual(receipt["status"], Status.VERIFIED_SUCCESS, receipt)

    def test_a_changed_dialog_clears_the_sequence(self):
        self._canvas()
        self._press("a", ["ctrl"])
        # The same control in a dialog whose text changed: the context digest moves,
        # so the select-all no longer describes the same place.
        self.controls(self.dialog("Delete this project? This cannot be undone.",
                                  self.button("OK", x=300, y=500),
                                  {"role": "document", "name": "canvas",
                                   "automation_id": "",
                                   "rect": {"left": 0, "top": 0, "width": 800,
                                            "height": 600},
                                   "enabled": True, "visible": True, "patterns": [],
                                   "focused": True, "children": []}))
        receipt = self._press("Delete")
        self.assertNotIn("select-all", receipt["approval"].get("reason", "").lower()
                         if receipt["status"] == Status.APPROVAL_REQUIRED else "")


class TestTheDefaultButtonComesFromTheDialogManager(unittest.TestCase):
    """The manager decides what Enter presses; the accessibility state fills a silence.

    ``STATE_SYSTEM_DEFAULT`` is supporting evidence. When the dialog manager answered
    that the dialog has no default button, a button the accessibility provider calls
    "default" is not one Enter will press, and naming it would be the guess this layer
    exists to avoid. When the manager never answered, the provider's answer is the only
    one there is, and it is used and labelled.

    Both cases are faked here so they run on every platform: the native checks in
    ``tests/test_phase1_uia_windows.py`` need a desktop, and these are the rules those
    checks depend on.
    """

    def _reported(self, *, manager, legacy, class_name="#32770"):
        from unittest import mock

        from core.host import win32 as win32_module
        from core.host.backend import WindowInfo

        # WindowsBackend refuses to be built off Windows, and this method only ever
        # asks it for one window, so it is given a stand-in rather than a real backend.
        backend = object.__new__(win32_module.WindowsBackend)
        backend.window_info = lambda handle: WindowInfo(handle=42, class_name=class_name)
        with mock.patch.object(win32_module.winapi, "dialog_default_id", manager), \
             mock.patch.object(win32_module.uia, "legacy_default", return_value=legacy), \
             mock.patch.object(win32_module.uia, "focused", return_value={}), \
             mock.patch.object(win32_module.uia, "dialog_flag",
                               return_value={"available": True, "dialog": True,
                                             "reason": ""}):
            return backend.enter_target(42, buttons_present=True)

    def _kind(self, reported):
        from core.host import activation

        target = activation.resolve(
            "Enter", (), focused=None,
            observation=activation.EnterObservation.from_dict(reported))
        return target

    def test_a_manager_that_says_none_is_not_overruled_by_the_provider(self):
        from core.host import activation

        def manager(handle, **kwargs):
            return None

        reported = self._reported(
            manager=manager,
            legacy={"available": True, "count": 1,
                    "default": {"name": "OK", "control_id": 1}, "reason": ""})
        self.assertIsNone(reported["default"],
                          "a default the dialog manager says does not exist was named")
        self.assertEqual(reported["default_source"], "")
        self.assertIn("no default button", reported["reason"])
        target = self._kind(reported)
        self.assertEqual(target.kind, activation.UNKNOWN)
        self.assertTrue(target.asks)

    def test_a_manager_that_never_answered_leaves_the_provider_its_answer(self):
        from core.host import activation
        from core.host.errors import HostUnavailable

        def manager(handle, **kwargs):
            raise HostUnavailable("window 42 did not answer DM_GETDEFID within 250 ms")

        reported = self._reported(
            manager=manager,
            legacy={"available": True, "count": 1,
                    "default": {"name": "OK", "control_id": 1}, "reason": ""})
        self.assertIsNotNone(reported["default"],
                             "the only evidence available was thrown away")
        self.assertEqual(reported["default_source"], "uia_legacy_state")
        self.assertEqual(reported["default"].get("control_id"), 1)
        target = self._kind(reported)
        self.assertEqual(target.kind, activation.FROM_DIALOG_DEFAULT)
        self.assertFalse(target.asks)

    def test_a_window_that_is_not_a_classic_dialog_keeps_the_providers_answer(self):
        """DM_GETDEFID is only an answer for a #32770.

        Any other window answers zero because it does not implement the message, which
        looks exactly like "no default" and means nothing. Suppressing the provider
        there would leave a custom dialog with no way to say what Enter presses.
        """
        from core.host import activation

        def manager(handle, **kwargs):
            return None

        reported = self._reported(
            manager=manager,
            legacy={"available": True, "count": 1,
                    "default": {"name": "Save", "control_id": 7}, "reason": ""},
            class_name="Chrome_WidgetWin_1")
        self.assertTrue(reported["dialog"], "a custom dialog is still a dialog")
        self.assertIsNotNone(reported["default"],
                             "a non-classic window's only evidence was thrown away")
        self.assertEqual(reported["default_source"], "uia_legacy_state")
        target = self._kind(reported)
        self.assertEqual(target.kind, activation.FROM_DIALOG_DEFAULT)


class TestThePressCarriesTheCommandItWasDecidedAbout(GuiCase):
    """The grant and the send name the WM_COMMAND the approval was about.

    Enter's target is a command id - the dialog's default, or the focused button - and a
    grant bound to one command cannot send another. That only works if the press carries
    the number at all, which is what this checks: the agent reads it from the same
    classification the receipt uses and puts it on the grant.
    """

    def test_the_grant_carries_the_command_the_dialog_reports(self):
        from unittest import mock

        from core.host import grants as grants_module

        self.controls(self.dialog("Choose a colour.",
                                  self.button("OK", x=300, y=500),
                                  self.button("Cancel", x=440, y=500, focused=True),
                                  title="Preferences"))
        asked = self.agent.request_approval("key.press",
                                            {"key": "Enter", "window": self.window})
        self.assertTrue(self.agent.policy.grant_approval(asked["token"]))
        with mock.patch.object(grants_module, "mint", wraps=grants_module.mint) as minted:
            receipt = self.agent.execute("key.press",
                                         {"key": "Enter", "window": self.window},
                                         approval_token=asked["token"])
        self.assertEqual(receipt["status"], Status.VERIFIED_SUCCESS, receipt)
        self.assertEqual(minted.call_args.kwargs.get("command_id"), 1, receipt["gui"])

    def test_a_key_that_activates_nothing_carries_no_command(self):
        from unittest import mock

        from core.host import grants as grants_module

        self.controls(self.dialog("Choose a colour.",
                                  self.button("OK", x=300, y=500),
                                  self.button("Cancel", x=440, y=500, focused=True),
                                  title="Preferences"))
        asked = self.agent.request_approval("key.press", {"key": "a", "window": self.window})
        self.assertTrue(self.agent.policy.grant_approval(asked["token"]))
        with mock.patch.object(grants_module, "mint", wraps=grants_module.mint) as minted:
            self.agent.execute("key.press", {"key": "a", "window": self.window},
                               approval_token=asked["token"])
        self.assertEqual(minted.call_args.kwargs.get("command_id"), 0)


class TestTheGrantCarriesTheTargetItWasApprovedFor(GuiCase):
    """The decision's digest reaches the grant and the send, not only the approval.

    The policy binds an approval to an action and a target by digest. The grant carries
    it and the backend presents it, so a target that changed between the approval and the
    dispatch is refused at the call that inserts the events.
    """

    def test_the_grant_and_the_send_carry_the_decisions_digest(self):
        from unittest import mock

        from core.host import grants as grants_module

        self.controls(self.dialog("Choose a colour.",
                                  self.button("OK", x=300, y=500),
                                  self.button("Cancel", x=440, y=500, focused=True),
                                  title="Preferences"))
        asked = self.agent.request_approval("key.press",
                                            {"key": "Enter", "window": self.window})
        self.assertTrue(self.agent.policy.grant_approval(asked["token"]))
        seen = {}
        real_press = self.backend.press_key

        def spy(key, modifiers=(), *, grant=None, command_id=0, digest=""):
            seen["digest"] = digest
            seen["grant_digest"] = getattr(grant, "digest", None)
            return real_press(key, modifiers, grant=grant, command_id=command_id,
                              digest=digest)

        with mock.patch.object(grants_module, "mint", wraps=grants_module.mint) as minted:
            self.backend.press_key = spy
            try:
                receipt = self.agent.execute("key.press",
                                             {"key": "Enter", "window": self.window},
                                             approval_token=asked["token"])
            finally:
                self.backend.press_key = real_press
        self.assertEqual(receipt["status"], Status.VERIFIED_SUCCESS, receipt)
        minted_digest = minted.call_args.kwargs.get("digest")
        self.assertTrue(minted_digest, "the grant was minted with no target digest")
        self.assertEqual(seen.get("digest"), minted_digest,
                         "the send presented a different target from the grant's")
        self.assertEqual(seen.get("grant_digest"), minted_digest)


class TestEnterIsKeptOnlyWhenTheControlAsksForIt(unittest.TestCase):
    """ES_MULTILINE is not enough; Windows gives Enter away without ES_WANTRETURN.

    The native suite recorded a multiline edit whose Enter reached the default button,
    and the layer had predicted the edit would keep it. The style word decides it, and
    these tests check both styles in the word rather than the one that looked sufficient.
    """

    def _style(self, style):
        from unittest import mock

        from core.host import winapi

        with mock.patch.object(winapi, "is_window", return_value=True), \
             mock.patch.object(winapi, "_libs",
                               return_value={"user32": mock.Mock(
                                   GetWindowLongW=mock.Mock(return_value=style))}):
            return winapi.control_is_multiline(42)

    def test_a_multiline_edit_that_wants_return_keeps_enter(self):
        from core.host import winapi

        self.assertTrue(self._style(winapi.ES_MULTILINE | winapi.ES_WANTRETURN))

    def test_a_multiline_edit_without_want_return_gives_enter_away(self):
        from core.host import winapi

        self.assertFalse(self._style(winapi.ES_MULTILINE),
                         "a multiline edit without ES_WANTRETURN keeps Enter, and "
                         "Windows hands it to the default button instead")

    def test_a_single_line_edit_with_want_return_still_gives_enter_away(self):
        from core.host import winapi

        self.assertFalse(self._style(winapi.ES_WANTRETURN))

    def test_a_control_with_neither_style_does_not_keep_enter(self):
        self.assertFalse(self._style(0))


class TestAKeyIsOnlySentWhileTheTargetIsInFront(GuiCase):
    """The foreground is read again at dispatch, not only before the classification.

    `_focus_for_input` puts the window in front and reads it back, and that happens
    before the classification, the authorisation and the revalidation. The keyboard goes
    wherever the foreground is at the instant SendInput runs, so a window that takes the
    foreground in between gets the key - and the receipt would still say the action was
    sent. Inside a full test process the native dialog received no WM_COMMAND at all
    while the same check passed standalone, which is this race with a witness.
    """

    def _approved_press(self, key: str = "Enter"):
        asked = self.agent.request_approval("key.press", {"key": key, "window": self.window})
        self.assertTrue(self.agent.policy.grant_approval(asked["token"]))
        return asked

    def test_a_press_carries_the_foreground_it_was_sent_under(self):
        asked = self._approved_press()
        receipt = self.agent.execute("key.press", {"key": "Enter", "window": self.window},
                                     approval_token=asked["token"])
        self.assertEqual(receipt["status"], Status.VERIFIED_SUCCESS, receipt)
        self.assertEqual(receipt["result"]["foreground"]["target"], self.window)
        self.assertEqual(receipt["result"]["foreground"]["foreground"], self.window)
        self.assertTrue(receipt["result"]["foreground"]["was_foreground"])

    def test_a_press_is_refused_when_another_window_takes_the_foreground(self):
        other = self.backend.add_window("Terminal")
        self.backend.focus_window(self.window)
        other_info = self.backend.window_info(other)
        real = self.backend.active_window
        reads = {"n": 0}

        def stolen():
            # The first read is the focus check, which sees the target; every read after
            # that sees the window that took the foreground while the rest of the work
            # ran. This is the race, made deterministic.
            reads["n"] += 1
            return real() if reads["n"] == 1 else other_info

        asked = self._approved_press()
        self.backend.active_window = stolen
        try:
            receipt = self.agent.execute("key.press",
                                         {"key": "Enter", "window": self.window},
                                         approval_token=asked["token"])
        finally:
            self.backend.active_window = real
        self.assertEqual(receipt["status"], Status.FAILED, receipt)
        self.assertIn("foreground", receipt["error"]["message"], receipt)
        self.assertEqual(self.backend.window(self.window).keys, [],
                         "a key was sent to a window that was not in front")

    def test_a_hotkey_is_refused_the_same_way(self):
        other = self.backend.add_window("Terminal")
        self.backend.focus_window(self.window)
        other_info = self.backend.window_info(other)
        real = self.backend.active_window
        reads = {"n": 0}

        def stolen():
            reads["n"] += 1
            return real() if reads["n"] == 1 else other_info

        asked = self.agent.request_approval("key.hotkey",
                                            {"keys": ["Control", "s"], "window": self.window})
        self.assertTrue(self.agent.policy.grant_approval(asked["token"]))
        self.backend.active_window = stolen
        try:
            receipt = self.agent.execute("key.hotkey",
                                         {"keys": ["Control", "s"], "window": self.window},
                                         approval_token=asked["token"])
        finally:
            self.backend.active_window = real
        self.assertEqual(receipt["status"], Status.FAILED, receipt)
        self.assertIn("foreground", receipt["error"]["message"], receipt)
        self.assertEqual(self.backend.window(self.window).keys, [])


class TestAnAbandonedCallBlocksTheNextOneOnThatWindow(GuiCase):
    """A call that hangs is left running in the OS, so the next one must not build on it.

    Python cannot cancel a Win32 call. What the layer can decide is whether to start a
    second operation on the same window while the first may still act: an Enter abandoned
    at the timeout can land afterwards, and a receipt written on top of it would describe
    an action the layer no longer controls.
    """

    def setUp(self):
        super().setUp()
        from dataclasses import replace

        from core.host import risk as risk_module

        # A short budget, so the test measures the rule and not the wait.
        self._spec = risk_module.OPERATIONS["key.press"]
        risk_module.OPERATIONS["key.press"] = replace(self._spec, timeout_s=0.05)
        self.addCleanup(risk_module.OPERATIONS.__setitem__, "key.press", self._spec)

    def _approved(self):
        asked = self.agent.request_approval("key.press", {"key": "Enter",
                                                          "window": self.window})
        self.assertTrue(self.agent.policy.grant_approval(asked["token"]))
        return asked

    def test_a_second_press_on_the_same_window_is_refused_while_the_first_is_alive(self):
        release = threading.Event()
        real = self.backend.press_key

        def hangs(*args, **kwargs):
            release.wait(10)
            return real(*args, **kwargs)

        self.backend.press_key = hangs
        asked = self._approved()
        try:
            first = self.agent.execute("key.press", {"key": "Enter", "window": self.window},
                                       approval_token=asked["token"])
            self.assertEqual(first["status"], Status.TIMED_OUT, first)
            self.assertTrue(first["error"]["detail"]["abandoned_thread"], first["error"])
            # The abandoned call is still alive, so a second operation on that window is
            # not started: its receipt could not describe what the first will do.
            asked_again = self._approved()
            second = self.agent.execute("key.press",
                                        {"key": "Enter", "window": self.window},
                                        approval_token=asked_again["token"])
            self.assertEqual(second["status"], Status.FAILED, second)
            self.assertIn("abandoned", second["error"]["message"], second)
            self.assertEqual(self.backend.window(self.window).keys, [],
                             "a key was sent while an abandoned call held the window")
        finally:
            release.set()

    def test_another_window_is_not_blocked_by_an_abandoned_call(self):
        other = self.backend.add_window("Notes")
        release = threading.Event()
        real = self.backend.press_key

        def hangs(*args, **kwargs):
            release.wait(10)
            return real(*args, **kwargs)

        self.backend.press_key = hangs
        asked = self._approved()
        try:
            first = self.agent.execute("key.press", {"key": "Enter", "window": self.window},
                                       approval_token=asked["token"])
            self.assertEqual(first["status"], Status.TIMED_OUT, first)
        finally:
            self.backend.press_key = real
            release.set()
        asked_again = self.agent.request_approval("key.press", {"key": "Enter",
                                                                "window": other})
        self.assertTrue(self.agent.policy.grant_approval(asked_again["token"]))
        second = self.agent.execute("key.press", {"key": "Enter", "window": other},
                                    approval_token=asked_again["token"])
        self.assertEqual(second["status"], Status.VERIFIED_SUCCESS, second)


class TestAStaleWindowIsRefused(GuiCase):
    """A handle is a number Windows reuses, and a window can close while work is in flight.

    The approval names a window. If that window closes and the number is handed to
    another one, the number is all that is left of the old identity, and acting on it
    would send the owner's approved keystroke into a window they never named.
    """

    def _approved(self):
        asked = self.agent.request_approval("key.press", {"key": "Enter",
                                                          "window": self.window})
        self.assertTrue(self.agent.policy.grant_approval(asked["token"]))
        return asked

    def test_a_handle_recycled_between_approval_and_dispatch_is_refused(self):
        asked = self._approved()
        # The same process and the same class, so process name and class cannot tell the
        # two windows apart - only the identity the approval actually bound can.
        self.backend.recycle_window(self.window, "Untitled - Notepad")
        receipt = self.agent.execute("key.press", {"key": "Enter", "window": self.window},
                                     approval_token=asked["token"])
        self.assertEqual(receipt["status"], Status.DENIED, receipt)
        self.assertFalse(receipt["approval"]["granted"], receipt["approval"])
        self.assertEqual(self.backend.window(self.window).keys, [],
                         "a key was sent into a window that merely inherited the number")

    def test_a_recycled_handle_with_the_same_title_is_still_refused(self):
        """The impostor: same number, same process, same class, same title.

        Nothing the layer can read tells these two windows apart, so the test is the
        binding rather than the identity: the approval was made against one window, and
        the digest it was bound to does not match the window that answers now.
        """
        asked = self._approved()
        self.backend.recycle_window(self.window, "Project Manager")
        receipt = self.agent.execute("key.press", {"key": "Enter", "window": self.window},
                                     approval_token=asked["token"])
        self.assertEqual(receipt["status"], Status.DENIED, receipt)
        self.assertEqual(self.backend.window(self.window).keys, [],
                         "a key was sent into a window that inherited the number and the "
                         "title")

    def test_the_refusal_names_the_window_that_changed(self):
        """A refusal the owner cannot read is the difference between retry and stop."""
        asked = self._approved()
        self.backend.recycle_window(self.window, "Untitled - Notepad")
        receipt = self.agent.execute("key.press", {"key": "Enter", "window": self.window},
                                     approval_token=asked["token"])
        self.assertEqual(receipt["status"], Status.DENIED, receipt)
        message = receipt["error"]["message"]
        self.assertIn("the target changed between the approval and the action", message)
        self.assertIn(f"handle {self.window} now is 'Untitled - Notepad'", message)

    def test_a_token_nobody_issued_is_not_blamed_on_the_window(self):
        """The other half of the distinction: an unknown token says so."""
        self._approved()
        receipt = self.agent.execute(
            "key.press", {"key": "Enter", "window": self.window},
            approval_token="sha256:" + "0" * 64 + ":never-issued")
        self.assertEqual(receipt["status"], Status.DENIED, receipt)
        message = receipt["error"]["message"]
        self.assertIn("no live approval for this action", message)
        self.assertNotIn("the target changed", message)

    def test_a_window_closed_between_approval_and_dispatch_is_refused(self):
        asked = self._approved()
        self.backend.close_window(self.window)
        receipt = self.agent.execute("key.press", {"key": "Enter", "window": self.window},
                                     approval_token=asked["token"])
        self.assertEqual(receipt["status"], Status.DENIED, receipt)
        self.assertFalse(receipt["approval"]["granted"], receipt["approval"])


class TestAWorkflowThatSwitchesApplications(GuiCase):
    """Act on one app, switch to another, come back - and the record says which was which.

    A handle is a number, and the same number can mean a different window after a
    switch. So the receipt names the application each action belonged to, and a handle
    held across the switch is re-checked rather than reused.
    """

    def _press(self, handle: int):
        asked = self.agent.request_approval("key.press", {"key": "Enter", "window": handle})
        self.assertTrue(self.agent.policy.grant_approval(asked["token"]))
        return self.agent.execute("key.press", {"key": "Enter", "window": handle},
                                  approval_token=asked["token"])

    def test_each_action_names_the_application_it_hit(self):
        other = self.backend.add_window("Notes")
        first = self._press(self.window)
        second = self._press(other)
        third = self._press(self.window)
        self.assertEqual(first["application"]["title"], "Project Manager", first)
        self.assertEqual(second["application"]["title"], "Notes", second)
        self.assertEqual(third["application"]["title"], "Project Manager", third)
        self.assertEqual(first["application"]["handle"], self.window)
        self.assertEqual(second["application"]["handle"], other)
        for receipt in (first, second, third):
            self.assertEqual(receipt["status"], Status.VERIFIED_SUCCESS, receipt)
            self.assertTrue(receipt["application"]["title"], receipt["application"])
        # The first window belongs to a process the simulated desktop knows, so its
        # application block names one; the second was added without a process, which is
        # a fact about the fixture and is recorded as empty rather than invented.
        self.assertEqual(first["application"]["process_name"], "app.exe")
        self.assertEqual(second["application"]["process_name"], "")

    def test_a_handle_held_across_a_switch_is_rechecked_rather_than_reused(self):
        other = self.backend.add_window("Notes")
        # The approval is given while the workflow is on A.
        asked = self.agent.request_approval("key.press", {"key": "Enter",
                                                          "window": self.window})
        self.assertTrue(self.agent.policy.grant_approval(asked["token"]))
        # The workflow goes to B, and while it is away A closes and its number is
        # handed to a different window of the same process.
        self.backend.focus_window(other)
        self.backend.recycle_window(self.window, "Project Manager (recycled)")
        receipt = self.agent.execute("key.press", {"key": "Enter", "window": self.window},
                                     approval_token=asked["token"])
        self.assertEqual(receipt["status"], Status.DENIED, receipt)
        self.assertEqual(self.backend.window(self.window).keys, [],
                         "a keystroke went to a window that merely inherited the number")


class TestADestructiveConfirmationCannotBePressedWithoutApproval(GuiCase):
    """The security regression set for the fail-open that this round introduced.

    A dialog whose title is the only thing that says it destroys, with a neutral body,
    OK focused, no default button. The IDOK fallback names the OK button, and for one
    commit that button lost the dialog it sits in, so the classification called it
    ordinary and Enter was delivered.

    These four checks are the property, not the incident. The first two fail if the
    target loses its dialog context or if approval enforcement is removed; the third
    pins the unknown-handler refusal, and the fourth pins the handler gap that is still
    open. Each of those two has its own mutation: see the class's commit.
    """

    def _delete_project(self):
        """The dialog is destructive in its title, and nowhere else.

        The body text is neutral on purpose. The older fixture said "cannot be undone"
        in the body, which the classification reads on its own, so these checks passed
        even when the button lost the dialog it sits in - the property they claim to
        guard was never exercised. Here the only source of the dialog is the title of
        the window the button sits in, which is what ``buttons_with_dialog`` carries
        onto the button: remove that carry and the two checks that classify and withhold
        Enter fail.
        """
        return self.controls(self.dialog(
            "Choose a colour.",
            self.button("OK", x=300, y=500, focused=True),
            self.button("Cancel", x=440, y=500),
            title="Delete project? This cannot be undone."))

    def test_the_operation_is_classified_destructive(self):
        self._delete_project()
        receipt = self.agent.execute("key.press", {"key": "Enter", "window": self.window})
        self.assertTrue(receipt["gui"]["destructive"], receipt["gui"])
        self.assertEqual(receipt["gui"]["enter"]["kind"], "dialog_default")
        self.assertEqual(receipt["gui"]["enter"]["source"], "idok")

    def test_enter_is_not_sent_without_approval(self):
        self._delete_project()
        receipt = self.agent.execute("key.press", {"key": "Enter", "window": self.window})
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertEqual(self.backend.window(self.window).keys, [],
                         "Enter reached a destructive dialog before the owner said yes")

    def test_a_target_with_no_known_handler_is_not_executed(self):
        # No default and no OK button: Enter sends IDOK to whatever handles it, and this
        # layer cannot say what that is. Not knowing is not permission.
        self.controls(self.dialog("This cannot be undone.",
                                  self.button("Cancel", x=440, y=500, focused=True),
                                  title="Delete project"))
        receipt = self.agent.execute("key.press", {"key": "Enter", "window": self.window})
        self.assertEqual(receipt["gui"]["enter"]["kind"], "unknown", receipt["gui"])
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertEqual(self.backend.window(self.window).keys, [])

    def _nested(self, app_title: str, dialog_title: str, *buttons):
        """An application window holding a dialog, the way a real confirmation nests.

        The destructive words are in the dialog's own title and nowhere else: no text
        node repeats them. That is the case a label taken from the outermost window gets
        wrong, and the one a real Win32 dialog presents - the question it asks is its
        caption, and its caption is the window the buttons sit in.
        """
        return {"role": "window", "name": app_title, "automation_id": "",
                "rect": {"left": 0, "top": 0, "width": 800, "height": 600},
                "enabled": True, "visible": True, "patterns": [],
                "children": [{"role": "window", "name": dialog_title,
                              "automation_id": "",
                              "rect": {"left": 100, "top": 100, "width": 400,
                                       "height": 200},
                              "enabled": True, "visible": True, "patterns": [],
                              "children": list(buttons)}]}

    def test_a_button_in_a_nested_dialog_is_labelled_with_that_dialog(self):
        """The nearest enclosing window is the one that says what the button means.

        "Project Manager" holds "Delete project? This cannot be undone.", and the OK
        inside it is the yes to that question. Labelled with the application's title it
        reads as an ordinary OK, and Enter is pressed without a question - which is the
        mistake, and it is why the label is the nearest window rather than the outermost.
        """
        self.controls(self._nested("Project Manager",
                                   "Delete project? This cannot be undone.",
                                   self.button("OK", x=140, y=140, focused=True),
                                   self.button("Cancel", x=280, y=140)))
        self.backend.set_enter_target(self.window, default=None, dialog=True)
        receipt = self.agent.execute("key.press", {"key": "Enter", "window": self.window})
        self.assertEqual(receipt["gui"]["dialog"],
                         "Delete project? This cannot be undone.", receipt["gui"])
        self.assertTrue(receipt["gui"]["destructive"], receipt["gui"])
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertEqual(self.backend.window(self.window).keys, [],
                         "Enter confirmed a destructive dialog without a question")

    def test_a_click_in_a_nested_dialog_is_labelled_with_that_dialog(self):
        """The same rule where the click path judges the control under the point."""
        self.controls(self._nested("Project Manager",
                                   "Delete project? This cannot be undone.",
                                   self.button("OK", x=140, y=140),
                                   self.button("Cancel", x=280, y=140)))
        receipt = self.agent.execute("mouse.click", {"x": 150, "y": 150})
        self.assertEqual(receipt["gui"]["dialog"],
                         "Delete project? This cannot be undone.", receipt["gui"])
        self.assertTrue(receipt["gui"]["destructive"], receipt["gui"])
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertEqual(self.backend.window(self.window).clicks, [],
                         "a click confirmed a destructive dialog without a question")

    def test_two_buttons_that_answer_to_one_command_id_are_refused(self):
        """A command id that names two buttons does not name one control.

        A dialog whose OK is the target, and a second button that answers to the same
        command id - the application wires IDOK to it, or gives it the identifier - so
        the id no longer says which handler receives the command. The layer can read the caption, the control id and the command id, and
        not the handler behind them, so this is a question rather than a guess: it asks
        again and nothing is sent.
        """
        handle = self._delete_project()
        self.backend.set_enter_target(handle, default=None, dialog=True)
        self.controls(self.dialog("Delete project? This cannot be undone.",
                                  self.button("OK", x=300, y=500, focused=True,
                                              control_id=1),
                                  self.button("Delete", x=440, y=500, control_id=1)))
        receipt = self.agent.execute("key.press", {"key": "Enter", "window": self.window})
        self.assertEqual(receipt["gui"]["enter"]["kind"], "unknown", receipt["gui"])
        self.assertIn("command id 1", receipt["gui"]["enter"]["reason"], receipt["gui"])
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertEqual(self.backend.window(self.window).keys, [],
                         "Enter reached a dialog whose command id names two handlers")

    def test_a_default_whose_command_id_is_claimed_twice_is_refused(self):
        """The same rule on the other branch: the dialog manager names the default.

        Here the ambiguity is not the IDOK fallback but a default button whose control
        id another button also carries, which is the branch nothing used to look at.
        """
        handle = self._delete_project()
        self.controls(self.dialog("Delete project? This cannot be undone.",
                                  self.button("OK", x=300, y=500, control_id=1),
                                  self.button("Delete", x=440, y=500, control_id=1)))
        self.backend.set_enter_target(handle,
                                      default={"role": "button", "name": "OK",
                                               "control_id": 1},
                                      dialog=True)
        receipt = self.agent.execute("key.press", {"key": "Enter", "window": self.window})
        self.assertEqual(receipt["gui"]["enter"]["kind"], "unknown", receipt["gui"])
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertEqual(self.backend.window(self.window).keys, [])




class TestAFlatTreeStillSaysWhichDialogTheButtonIsIn(GuiCase):
    """The tree Windows actually hands over is not always nested.

    `win32.gui_tree` reads UI Automation first and appends the Win32 child list to those
    nodes *as siblings* when the provider exposes no buttons - which is what a classic
    dialog looks like on a machine where UIA sees the window and not its controls. A walk
    that inherits the enclosing window's title finds no enclosing window in that tree, so
    every button lost its dialog and a destructive dialog's OK was graded ordinary. The
    Windows job found it: `H2: ... kind identified_safe, destructive False, asks False,
    the OK button carries ''`.
    """

    def _flat_delete_project(self):
        return [
            {"role": "window", "name": "Delete this project?", "automation_id": "",
             "rect": {"left": 0, "top": 0, "width": 400, "height": 200},
             "enabled": True, "visible": True, "patterns": []},
            {"role": "button", "name": "Delete", "automation_id": "",
             "rect": {"left": 30, "top": 150, "width": 80, "height": 26},
             "enabled": True, "visible": True, "patterns": [], "control_id": 6003},
            {"role": "button", "name": "Cancel", "automation_id": "",
             "rect": {"left": 130, "top": 150, "width": 80, "height": 26},
             "enabled": True, "visible": True, "patterns": [], "control_id": 2},
            {"role": "button", "name": "OK", "automation_id": "",
             "rect": {"left": 230, "top": 150, "width": 80, "height": 26},
             "enabled": True, "visible": True, "patterns": [], "control_id": 1},
        ]

    def test_the_ok_button_carries_the_window_it_was_read_from(self):
        from core.host import gui

        buttons = gui.buttons_with_dialog(self._flat_delete_project(),
                                          window_title="Delete this project?")
        named = [b for b in buttons if b.get("name") == "OK"]
        self.assertTrue(named, buttons)
        self.assertEqual(named[0].get("dialog"), "Delete this project?", named[0])

    def test_the_target_the_fallback_names_carries_the_dialog_too(self):
        """The consequence, not just the label: the resolved target keeps the dialog.

        The simulated backend cannot declare an IDOK fallback, so this drives the
        resolver the way the Windows backend answers - a dialog, no default, buttons
        present - with the flat button list the Win32 merge produces.
        """
        from core.host import activation, gui

        buttons = gui.buttons_with_dialog(self._flat_delete_project(),
                                          window_title="Delete this project?")
        observation = activation.EnterObservation(
            available=True, dialog=True, dialog_source="class", default=None,
            default_source="none", buttons_present=True)
        target = activation.resolve("Enter", (), focused=None,
                                    observation=observation,
                                    window_title="Delete this project?", buttons=buttons)
        self.assertIsNotNone(target)
        self.assertEqual(target.kind, "dialog_default", target.kind)
        self.assertEqual((target.control or {}).get("control_id"), 1, target.control)
        self.assertEqual(target.dialog_title, "Delete this project?",
                         "the target the IDOK fallback named lost the dialog")
        self.assertTrue(target.dialog, "the target is not marked as a dialog at all")

    def test_a_destructive_dialog_in_a_flat_tree_still_asks(self):
        self.controls(*self._flat_delete_project())
        receipt = self.agent.execute("key.press", {"key": "Enter", "window": self.window})
        self.assertTrue(receipt["gui"]["destructive"], receipt["gui"])
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertEqual(self.backend.window(self.window).keys, [],
                         "Enter reached a destructive dialog in a flat tree")
