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
               enabled: bool = True, focused: bool = False):
        return {"role": role, "name": name, "automation_id": automation_id,
                "rect": {"left": x, "top": y, "width": width, "height": height},
                "enabled": enabled, "visible": True, "patterns": ["invoke"],
                "focused": focused, "children": []}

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
        # "OK" is only dangerous in a dialog about something dangerous.
        self.controls(self.dialog("Choose a colour for the chart.",
                                  self.button("OK", x=300, y=500, focused=True)))
        receipt = self.press("Enter")
        self.assertEqual(receipt["status"], Status.VERIFIED_SUCCESS, receipt)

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
        self.assertIn("could not be identified", receipt["approval"]["reason"].lower())
        self.assertFalse(receipt["gui"]["identified"], receipt["gui"])
        self.assertEqual(receipt["gui"]["source"], "none")

    def test_a_click_outside_every_control_asks(self):
        self.controls(self.button("Save", x=0, y=0, width=50, height=20))
        receipt = self.click(x=400, y=400)
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)
        self.assertFalse(receipt["gui"]["identified"], receipt["gui"])

    def test_enter_with_nothing_identifiable_under_the_focus_asks(self):
        self.backend.add_gui(self.window, [])
        receipt = self.press("Enter")
        self.assertEqual(receipt["status"], Status.APPROVAL_REQUIRED, receipt)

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
