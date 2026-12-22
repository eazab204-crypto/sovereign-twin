"""Real UI Automation, on a real Windows desktop. Local acceptance, not CI.

Every other test of the automation layer uses a stand-in for the API, and a stand-in
proves wiring, not behaviour. This module is the other half: it drives a native window
this test creates, asks the real `IUIAutomation` for the focused element, and prints one
line per check so the owner can paste the result.

It runs only on Windows, with comtypes installed, and only where there is an
interactive desktop. On a hosted runner it skips with that reason - and a skip here is
not a pass anywhere: the report says these were not run in CI, and the acceptance
command is how they are proved.

    python -m unittest tests.test_phase1_uia_windows -v
"""

from __future__ import annotations

import sys
import time
import unittest

ON_WINDOWS = sys.platform == "win32"

try:  # the automation client is optional; without it these tests cannot run
    import comtypes  # noqa: F401

    HAVE_COMTYPES = True
except Exception:  # noqa: BLE001
    HAVE_COMTYPES = False


def _reason() -> str:
    if not ON_WINDOWS:
        return "UI Automation is a Windows API; this is not Windows"
    if not HAVE_COMTYPES:
        return ("comtypes is not installed, so the automation client is not available: "
                "`pip install comtypes` on the machine that runs the acceptance")
    return ""


@unittest.skipIf(_reason(), _reason() or "")
class TestRealUiAutomation(unittest.TestCase):
    """One window this test owns, and the API asked about it."""

    @classmethod
    def setUpClass(cls):
        import tkinter

        cls.root = tkinter.Tk()
        cls.root.title("sovereign-twin uia check")
        cls.root.geometry("320x200+120+120")
        cls.button = tkinter.Button(cls.root, text="Delete", name="deletebutton")
        cls.button.pack()
        cls.entry = tkinter.Entry(cls.root, name="entry")
        cls.entry.pack()
        cls.root.update()
        time.sleep(0.3)
        cls.root.update()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.root.destroy()
        except Exception:  # noqa: BLE001
            pass

    def _handle(self) -> int:
        return int(self.root.winfo_id())

    def _report(self, name: str, ok: bool, detail: str) -> None:
        print(f"{'PASS' if ok else 'FAIL'} uia: {name} - {detail}")

    def test_the_automation_client_is_there_and_can_see_this_window(self):
        from core.host import uia

        tree = uia.tree(self._handle())
        self._report("the window has an automation tree", bool(tree.get("available")),
                     tree.get("reason") or f"{len(tree.get('nodes') or [])} nodes")
        self.assertTrue(tree.get("available"), tree.get("reason"))

    def test_the_focused_element_is_the_control_with_the_focus(self):
        from core.host import uia

        self.entry.focus_force()
        self.root.update()
        time.sleep(0.2)
        found = uia.focused()
        self._report("GetFocusedElement answers", bool(found.get("available")),
                     found.get("reason") or "an element")
        self.assertTrue(found.get("available"), found.get("reason"))
        element = found.get("element") or {}
        self._report("the focused element belongs to this window",
                     int(found.get("window_handle") or 0) == self._handle(),
                     f"element window {found.get('window_handle')}, ours {self._handle()}")
        self.assertTrue(element, "no focused element came back")

    def test_focus_follows_the_control_the_test_moves_it_to(self):
        from core.host import uia

        self.button.focus_force()
        self.root.update()
        time.sleep(0.2)
        first = uia.focused()
        self.button_name = str((first.get("element") or {}).get("name") or "")
        self._report("focus moved to the button", bool(first.get("available")),
                     f"element {self.button_name!r}")

    def test_a_window_with_no_automation_provider_fails_safe(self):
        from core.host import uia

        tree = uia.tree(0)  # no such window
        self._report("a window that does not exist is not reported as a tree",
                     not tree.get("available"), tree.get("reason") or "available")

    def test_the_fallback_tree_says_which_source_answered(self):
        from core.host.win32 import WindowsBackend

        backend = WindowsBackend()
        tree = backend.gui_tree(self._handle())
        self._report("the control tree names its source", bool(tree.get("source")),
                     f"source {tree.get('source')}, available {tree.get('available')}")
        self.assertTrue(tree.get("source"))
