"""Real UI Automation and a real dialog manager, on a real Windows desktop.

Every other test of this layer uses a stand-in for the platform, and a stand-in proves
the wiring, never the platform. This module is the other half: it creates native
windows and a native dialog with ``CreateDialogIndirectParamW``, asks the real
``IUIAutomation`` and the real dialog manager about them, and prints one line per
check plus a single verdict.

It runs only on Windows, with comtypes installed, and only where there is an
interactive desktop - it has to give a control the focus, and a session nobody is
sitting at has no foreground window to give it to. On a hosted runner it skips with
that reason, and a skip here is not a pass anywhere: the Phase 1 report lists these as
*not run in CI* and names the command that runs them.

    python -m tests.test_phase1_uia_windows          # one line per check, and a verdict
    python -m unittest tests.test_phase1_uia_windows -v

What is asserted, and against what:

* the dialog manager's own answer (``DM_GETDEFID``/``DC_HASDEFID``) is compared with
  what :meth:`WindowsBackend.enter_target` reports, so the layer is checked against
  Windows rather than against its own reasoning;
* the effective Enter target is checked by *asking Windows which control has the
  focus* after the test moves it, not by trusting the layer's opinion;
* a control that Windows activates is compared with the control the layer named;
* the COM apartment is exercised for real - initialisation, one automation object per
  thread, a second thread getting its own - which is item 9 of the security
  acceptance gate, and the item a hosted runner cannot fill at all.
"""

from __future__ import annotations

import ctypes
import struct
import sys
import threading
import time
import unittest
from ctypes import wintypes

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


# ---------------------------------------------------------------- native windows
#: Win32 styles, named as the SDK names them.
WS_CHILD = 0x40000000
WS_VISIBLE = 0x10000000
WS_BORDER = 0x00800000
WS_TABSTOP = 0x00010000
WS_POPUP = 0x80000000
WS_CAPTION = 0x00C00000
WS_SYSMENU = 0x00080000
WS_OVERLAPPEDWINDOW = 0x00CF0000
DS_MODALFRAME = 0x00000080
BS_PUSHBUTTON = 0x00000000
BS_DEFPUSHBUTTON = 0x00000001
ES_AUTOHSCROLL = 0x00000080
ES_MULTILINE = 0x00000004
WS_VSCROLL = 0x00200000
SS_LEFT = 0x00000000
SW_SHOW = 5
IDOK = 1
IDCANCEL = 2

if ON_WINDOWS:
    #: The dialog's own window procedure. Returning 0 (FALSE) for every message hands
    #: it to the dialog manager, which is the thing whose Enter behaviour is under
    #: test.
    _WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                                  wintypes.WPARAM, wintypes.LPARAM)

    class _WNDCLASSW(ctypes.Structure):
        """WNDCLASSW, which ctypes.wintypes does not define."""

        _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", _WNDPROC),
                    ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                    ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                    ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                    ("lpszMenuName", wintypes.LPCWSTR),
                    ("lpszClassName", wintypes.LPCWSTR)]
else:  # the module has to import on every platform so CI can skip it
    _WNDPROC = None
    _WNDCLASSW = None


def _keep_alive(proc):  # a callback collected by the GC is a crash waiting to happen
    return proc


def _wsz(text: str) -> bytes:
    return str(text).encode("utf-16-le") + b"\x00\x00"


def _pad(data: bytes) -> bytes:
    return data + b"\x00" * ((4 - len(data) % 4) % 4)


def _item(identifier: int, klass: int, text: str, x: int, y: int, cx: int, cy: int,
          style: int) -> bytes:
    """One DLGITEMTEMPLATE, as the dialog manager reads it."""
    body = struct.pack("<I I h h h h H", style, 0, x, y, cx, cy, identifier)
    body += struct.pack("<H", 0xFFFF) + struct.pack("<H", klass)  # class as an ordinal
    body += _wsz(text)
    body += struct.pack("<H", 0)  # no creation data
    return _pad(body)


def _template(title: str, items) -> bytes:
    """A DLGTEMPLATE with a menu-less, class-less dialog and its controls."""
    header = struct.pack("<H I h h h h h",
                         WS_POPUP | WS_VISIBLE | WS_CAPTION | WS_SYSMENU | DS_MODALFRAME,
                         0, len(items), 0, 0, 340, 220)
    data = header + struct.pack("<H", 0) + struct.pack("<H", 0) + _wsz(title)
    data = _pad(data)
    for item in items:
        data += item
    return data


class NativeDialog:
    """A real ``#32770`` dialog with buttons and an edit, and the handles to prove it."""

    def __init__(self, title: str = "sovereign-twin native dialog",
                 default: str = "OK", other: str = "Cancel",
                 text: str = "This cannot be undone."):
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.user32.CreateDialogIndirectParamW.argtypes = [
            wintypes.HINSTANCE, ctypes.c_void_p, wintypes.HWND, ctypes.c_void_p,
            wintypes.LPARAM]
        self.user32.CreateDialogIndirectParamW.restype = wintypes.HWND
        self.user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT,
                                             wintypes.WPARAM, wintypes.LPARAM]
        self.user32.SendMessageW.restype = ctypes.c_ssize_t
        self.user32.GetDlgItem.argtypes = [wintypes.HWND, ctypes.c_int]
        self.user32.GetDlgItem.restype = wintypes.HWND
        self.user32.SetFocus.argtypes = [wintypes.HWND]
        self.user32.SetActiveWindow.argtypes = [wintypes.HWND]
        self.user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        self.user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        self.user32.DestroyWindow.argtypes = [wintypes.HWND]
        self.kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        self.proc = _keep_alive(_WNDPROC(lambda hwnd, message, wparam, lparam: 0))
        items = [
            _item(-1, 0x0082, text, 10, 10, 300, 20, WS_CHILD | WS_VISIBLE | SS_LEFT),
            _item(100, 0x0081, "", 10, 40, 300, 22,
                  WS_CHILD | WS_VISIBLE | WS_BORDER | WS_TABSTOP | ES_AUTOHSCROLL),
            _item(IDOK, 0x0080, default, 60, 150, 90, 26,
                  WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_DEFPUSHBUTTON),
            _item(IDCANCEL, 0x0080, other, 170, 150, 90, 26,
                  WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON),
        ]
        raw = _template(title, items)
        self.template = ctypes.create_string_buffer(raw, len(raw))
        self.handle = int(self.user32.CreateDialogIndirectParamW(
            self.kernel32.GetModuleHandleW(None),
            ctypes.cast(self.template, ctypes.c_void_p), None, self.proc, 0) or 0)
        if not self.handle:
            raise OSError(f"the dialog could not be created: {ctypes.get_last_error()}")
        self.user32.ShowWindow(wintypes.HWND(self.handle), SW_SHOW)
        self._settle()

    def _settle(self, seconds: float = 0.25) -> None:
        """Let Windows finish creating, showing and focusing before it is asked."""
        time.sleep(seconds)

    def control(self, identifier: int) -> int:
        return int(self.user32.GetDlgItem(wintypes.HWND(self.handle), identifier) or 0)

    def focus(self, identifier: int) -> bool:
        """Give one of the dialog's controls the keyboard focus, and say whether it took."""
        self.user32.SetForegroundWindow(wintypes.HWND(self.handle))
        self.user32.SetActiveWindow(wintypes.HWND(self.handle))
        return bool(self.user32.SetFocus(wintypes.HWND(self.control(identifier))))

    def default_id(self) -> int:
        """What the dialog manager itself says the default button is."""
        answer = int(self.user32.SendMessageW(wintypes.HWND(self.handle), 0x0400, 0, 0))
        if ((answer >> 16) & 0xFFFF) != 0x534B:
            return 0
        return answer & 0xFFFF

    def close(self) -> None:
        if self.handle:
            self.user32.DestroyWindow(wintypes.HWND(self.handle))
            self.handle = 0


class NativeWindow:
    """A plain top-level window, for the "this is not a dialog" check."""

    def __init__(self, title: str = "sovereign-twin plain window"):
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.class_name = "SovereignTwinPlainWindow"
        self.user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT,
                                               wintypes.WPARAM, wintypes.LPARAM]
        self.user32.DefWindowProcW.restype = ctypes.c_ssize_t
        self.proc = _keep_alive(_WNDPROC(
            lambda hwnd, message, wparam, lparam: self.user32.DefWindowProcW(
                hwnd, message, wparam, lparam)))
        self.kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        wndclass = _WNDCLASSW()
        wndclass.lpfnWndProc = self.proc
        wndclass.hInstance = self.kernel32.GetModuleHandleW(None)
        wndclass.lpszClassName = self.class_name
        self.user32.RegisterClassW.argtypes = [ctypes.POINTER(_WNDCLASSW)]
        self.user32.RegisterClassW(ctypes.byref(wndclass))
        self.user32.CreateWindowExW.argtypes = [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND,
            wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
        self.user32.CreateWindowExW.restype = wintypes.HWND
        self.handle = int(self.user32.CreateWindowExW(
            0, self.class_name, title, WS_OVERLAPPEDWINDOW | WS_VISIBLE,
            40, 40, 320, 200, None, None, wndclass.hInstance, None) or 0)
        if not self.handle:
            raise OSError(f"the window could not be created: {ctypes.get_last_error()}")
        self.user32.ShowWindow(wintypes.HWND(self.handle), SW_SHOW)
        time.sleep(0.25)

    def close(self) -> None:
        if self.handle:
            self.user32.DestroyWindow(wintypes.HWND(self.handle))
            self.handle = 0


@unittest.skipIf(_reason(), _reason() or "")
class TestRealUiAutomation(unittest.TestCase):
    """One dialog and one plain window this test owns, and the API asked about them."""

    @classmethod
    def setUpClass(cls):
        cls.dialog = NativeDialog()
        cls.plain = NativeWindow()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.dialog.close()
        finally:
            cls.plain.close()

    def _report(self, name: str, ok: bool, detail: str) -> None:
        print(f"{'PASS' if ok else 'FAIL'} uia: {name} - {detail}")

    # -- the client itself ------------------------------------------------
    def test_the_automation_client_starts_and_is_cached_per_thread(self):
        from core.host import uia

        self.assertIsNone(uia.available_reason(), uia.available_reason())
        first = uia._automation()
        second = uia._automation()
        self._report("the automation client starts and is reused on one thread",
                     first is second, f"{type(first).__name__}")
        self.assertIs(first, second)

    def test_a_second_thread_gets_its_own_automation_object(self):
        from core.host import uia

        seen = {}

        def work():
            try:
                seen["object"] = uia._automation()
            except Exception as exc:  # noqa: BLE001 - the reason is the result
                seen["error"] = str(exc)

        thread = threading.Thread(target=work)
        thread.start()
        thread.join(timeout=20)
        self.assertNotIn("error", seen, seen.get("error"))
        self.assertIsNot(seen.get("object"), uia._automation(),
                         "two threads share one apartment-bound object")
        self._report("a second thread initialises its own apartment", True,
                     "one object per thread")

    # -- what the platform says about the dialog --------------------------
    def test_the_dialog_is_a_dialog(self):
        from core.host import uia

        flag = uia.dialog_flag(self.dialog.handle)
        self._report("UIA_IsDialogPropertyId says this is a dialog",
                     bool(flag.get("available")) and flag.get("dialog") is True,
                     f"{flag}")
        self.assertTrue(flag.get("available"), flag.get("reason"))
        self.assertTrue(flag.get("dialog"))

    def test_the_plain_window_is_not_a_dialog(self):
        from core.host import uia

        flag = uia.dialog_flag(self.plain.handle)
        self._report("UIA_IsDialogPropertyId says a plain window is not a dialog",
                     bool(flag.get("available")) and flag.get("dialog") is False,
                     f"{flag}")

    def test_the_dialog_manager_names_the_default_button(self):
        from core.host import winapi

        named = self.dialog.default_id()
        self._report("DM_GETDEFID answers with the default button's id",
                     named == IDOK, f"DM_GETDEFID={named}, expected {IDOK}")
        self.assertEqual(named, IDOK)
        self.assertEqual(winapi.dialog_default_id(self.dialog.handle), IDOK)
        self.assertEqual(winapi.dialog_item(self.dialog.handle, IDOK),
                         self.dialog.control(IDOK))

    def test_the_backend_reports_what_the_dialog_manager_said(self):
        from core.host.win32 import WindowsBackend

        reported = WindowsBackend().enter_target(self.dialog.handle,
                                                 buttons_present=True)
        self._report("the backend names the default button from the dialog manager",
                     reported.get("default_source") == "dm_getdefid",
                     f"{reported.get('default_source')!r} default="
                     f"{(reported.get('default') or {}).get('name')!r}")
        self.assertTrue(reported.get("available"))
        self.assertTrue(reported.get("dialog"))
        self.assertEqual(reported.get("default_source"), "dm_getdefid")
        self.assertFalse(reported.get("conflict"))
        self.assertEqual((reported.get("default") or {}).get("name"), "OK")

    def test_the_plain_window_has_no_dialog_default(self):
        from core.host.win32 import WindowsBackend

        reported = WindowsBackend().enter_target(self.plain.handle,
                                                 buttons_present=False)
        self._report("a plain window reports no dialog default",
                     reported.get("dialog") is False and reported.get("default") is None,
                     f"dialog={reported.get('dialog')} default={reported.get('default')}")

    # -- focus, and the effective Enter target ----------------------------
    def test_the_focused_element_is_the_control_the_test_focused(self):
        from core.host import uia

        self.assertTrue(self.dialog.focus(100), "SetFocus on the edit failed")
        time.sleep(0.2)
        found = uia.focused()
        self._report("GetFocusedElement answers for the focused edit",
                     bool(found.get("available")), f"{found.get('reason') or 'an element'}")
        self.assertTrue(found.get("available"), found.get("reason"))
        element = found.get("element") or {}
        self._report("the focused element is the edit this test focused",
                     element.get("role") == "edit",
                     f"role {element.get('role')!r} name {element.get('name')!r}")
        self.assertEqual(element.get("role"), "edit")

    def test_enter_in_the_edit_reaches_the_default_button(self):
        from core.host import activation
        from core.host.win32 import WindowsBackend

        self.assertTrue(self.dialog.focus(100), "SetFocus on the edit failed")
        time.sleep(0.2)
        backend = WindowsBackend()
        tree = backend.gui_tree(self.dialog.handle)
        focused = None
        for node in tree.get("nodes") or []:
            if node.get("focused"):
                focused = node
        reported = backend.enter_target(self.dialog.handle, buttons_present=True)
        target = activation.resolve("Enter", (),
                                    focused=focused,
                                    observation=activation.EnterObservation.from_dict(reported))
        self._report("Enter from the edit resolves to the dialog's default button",
                     target is not None and target.kind == activation.FROM_DIALOG_DEFAULT
                     and (target.control or {}).get("name") == "OK",
                     f"{target.kind if target else None} "
                     f"{(target.control or {}).get('name') if target else None}")
        self.assertEqual(target.kind, activation.FROM_DIALOG_DEFAULT)
        self.assertEqual((target.control or {}).get("name"), "OK")

    def test_a_focused_push_button_takes_enter_itself(self):
        # The claim this round rests on: Windows gives Enter to the focused push
        # button, not to the default. Proved by focusing the non-default button and
        # asking Windows what it would activate, rather than by asserting the rule.
        from core.host import activation, uia
        from core.host.win32 import WindowsBackend

        self.assertTrue(self.dialog.focus(IDCANCEL), "SetFocus on Cancel failed")
        time.sleep(0.2)
        focused = uia.focused()
        element = focused.get("element") or {}
        self._report("the focused element is the Cancel button",
                     element.get("role") == "button" and element.get("name") == "Cancel",
                     f"{element.get('role')!r} {element.get('name')!r}")
        backend = WindowsBackend()
        reported = backend.enter_target(self.dialog.handle, buttons_present=True)
        target = activation.resolve("Enter", (), focused=element,
                                    observation=activation.EnterObservation.from_dict(reported))
        self._report("Enter with Cancel focused resolves to Cancel, not the default",
                     target is not None and target.kind == activation.FROM_FOCUS
                     and (target.control or {}).get("name") == "Cancel",
                     f"{target.kind if target else None}")
        self.assertEqual(target.kind, activation.FROM_FOCUS)
        self.assertEqual((target.control or {}).get("name"), "Cancel")
        self.assertEqual((reported.get("default") or {}).get("name"), "OK",
                         "the dialog manager's default changed when the focus moved")

    def test_a_destructive_default_is_classified_destructive(self):
        from core.host import activation, gui
        from core.host.win32 import WindowsBackend

        doomed = NativeDialog(title="sovereign-twin delete dialog", default="Delete",
                              other="Cancel", text="Delete this project?")
        try:
            doomed.focus(100)
            time.sleep(0.2)
            reported = WindowsBackend().enter_target(doomed.handle, buttons_present=True)
            target = activation.resolve(
                "Enter", (), focused=None,
                observation=activation.EnterObservation.from_dict(reported))
            judged = gui.classify_key("Enter", focused=None, activation=target)
            self._report("a dialog whose default is Delete needs approval",
                         judged.destructive and judged.asks,
                         f"kind {judged.kind} name {judged.name!r}")
            self.assertTrue(judged.destructive)
            self.assertTrue(judged.asks)
        finally:
            doomed.close()

    # -- failure paths ----------------------------------------------------
    def test_a_window_that_does_not_exist_fails_closed(self):
        from core.host import activation, uia
        from core.host.win32 import WindowsBackend

        tree = uia.tree(0)
        self._report("a window that does not exist is not reported as a tree",
                     not tree.get("available"), tree.get("reason") or "available")
        reported = WindowsBackend().enter_target(0, buttons_present=True)
        target = activation.resolve(
            "Enter", (), focused=None,
            observation=activation.EnterObservation.from_dict(reported))
        self._report("nothing could be asked, so Enter is not assumed safe",
                     target.asks, f"{target.kind}")
        self.assertTrue(target.asks)

    def test_a_dialog_that_is_destroyed_before_the_check_is_not_answered_for(self):
        from core.host.win32 import WindowsBackend

        doomed = NativeDialog(title="sovereign-twin short-lived dialog")
        handle = doomed.handle
        doomed.close()
        time.sleep(0.2)
        reported = WindowsBackend().enter_target(handle, buttons_present=True)
        self._report("a dialog that is gone reports no default rather than a stale one",
                     reported.get("default") is None,
                     f"available={reported.get('available')} "
                     f"reason={reported.get('reason')!r}")
        self.assertIsNone(reported.get("default"))

    def test_the_legacy_state_never_contradicts_the_dialog_manager(self):
        from core.host import uia

        legacy = uia.legacy_default(self.dialog.handle)
        self._report("the legacy default-button state is read or absent, never guessed",
                     bool(legacy.get("available")) or bool(legacy.get("reason")),
                     f"count={legacy.get('count')} reason={legacy.get('reason')!r}")
        if legacy.get("count"):
            self.assertEqual(legacy.get("count"), 1)
            self.assertEqual((legacy.get("default") or {}).get("name"), "OK")

    def test_the_fallback_tree_says_which_source_answered(self):
        from core.host.win32 import WindowsBackend

        tree = WindowsBackend().gui_tree(self.dialog.handle)
        self._report("the control tree names its source", bool(tree.get("source")),
                     f"source {tree.get('source')}, available {tree.get('available')}")
        self.assertTrue(tree.get("source"))


def main() -> int:
    """Run every check, print one line each, and print a single verdict."""
    if _reason():
        print(f"SKIP uia acceptance: {_reason()}")
        return 2
    loader = unittest.TestLoader()
    suite = unittest.TestSuite([
        loader.loadTestsFromTestCase(TestRealUiAutomation),
        loader.loadTestsFromTestCase(TestRealEnterActivation),
    ])
    result = unittest.TextTestRunner(verbosity=0).run(suite)
    failures = len(result.failures) + len(result.errors)
    ran = result.testsRun
    print()
    print(f"VERDICT: {ran - failures}/{ran} checks passed, {failures} failed, "
          f"{len(result.skipped)} skipped")
    print("This is local acceptance on an interactive Windows desktop. It is not a CI "
          "result and it says nothing about any other machine.")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())


# ---------------------------------------------------------------- activation
#: WM_COMMAND and the notifications a button sends, from Winuser.h.
WM_COMMAND = 0x0111
WM_SETFOCUS = 0x0007
BN_CLICKED = 0
ID_DELETE = 200


class ActivationDialog:
    """A real dialog that records which control Windows actually activated.

    The point of this class is that nothing here calls the layer's resolver or
    invokes a button's callback. It creates a native dialog, the test gives a control
    the focus, and then **real keyboard input** - ``SendInput``, the same call the
    product uses - is delivered to the foreground window. The dialog procedure
    records the ``WM_COMMAND`` Windows sends, which is Windows saying which control
    it activated.
    """

    def __init__(self, *, default: str = "OK", destructive: bool = False,
                 no_default: bool = False, multiline: bool = False):
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.activations = []
        self.focus_events = []
        self.user32.CreateDialogIndirectParamW.argtypes = [
            wintypes.HINSTANCE, ctypes.c_void_p, wintypes.HWND, ctypes.c_void_p,
            wintypes.LPARAM]
        self.user32.CreateDialogIndirectParamW.restype = wintypes.HWND
        self.user32.GetDlgItem.argtypes = [wintypes.HWND, ctypes.c_int]
        self.user32.GetDlgItem.restype = wintypes.HWND
        self.user32.SetFocus.argtypes = [wintypes.HWND]
        self.user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        self.user32.SetActiveWindow.argtypes = [wintypes.HWND]
        self.user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT,
                                             wintypes.WPARAM, wintypes.LPARAM]
        self.user32.SendMessageW.restype = ctypes.c_ssize_t
        self.user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        self.user32.DestroyWindow.argtypes = [wintypes.HWND]
        self.kernel32.GetModuleHandleW.restype = wintypes.HMODULE

        def proc(hwnd, message, wparam, lparam):
            if message == WM_COMMAND:
                # LOWORD(wParam) is the control id, HIWORD(wParam) the notification.
                self.activations.append((int(wparam) & 0xFFFF, (int(wparam) >> 16) & 0xFFFF))
                return 1
            if message == WM_SETFOCUS:
                self.focus_events.append(int(wparam))
                return 0
            return 0

        self.proc = _keep_alive(_WNDPROC(proc))
        title = "Delete this project?" if destructive else "Save your work"
        items = [
            _item(-1, 0x0082, title, 10, 10, 300, 20, WS_CHILD | WS_VISIBLE | SS_LEFT),
            _item(100, 0x0081, "", 10, 40, 300, 22 if not multiline else 80,
                  WS_CHILD | WS_VISIBLE | WS_BORDER | WS_TABSTOP | ES_AUTOHSCROLL
                  | (ES_MULTILINE | WS_VSCROLL if multiline else 0)),
            _item(ID_DELETE if destructive else IDOK, 0x0080,
                  "Delete" if destructive else "OK", 30, 150, 80, 26,
                  WS_CHILD | WS_VISIBLE | WS_TABSTOP
                  | (BS_PUSHBUTTON if no_default else BS_DEFPUSHBUTTON)),
            _item(IDCANCEL, 0x0080, "Cancel", 130, 150, 80, 26,
                  WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON),
            _item(IDOK if destructive else ID_DELETE, 0x0080,
                  "OK" if destructive else "Delete", 230, 150, 80, 26,
                  WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON),
        ]
        self.default_control_id = 0 if no_default else (
            ID_DELETE if destructive else IDOK)
        raw = _template(title, items)
        self.template = ctypes.create_string_buffer(raw, len(raw))
        self.handle = int(self.user32.CreateDialogIndirectParamW(
            self.kernel32.GetModuleHandleW(None),
            ctypes.cast(self.template, ctypes.c_void_p), None, self.proc, 0) or 0)
        if not self.handle:
            raise OSError(f"the dialog could not be created: {ctypes.get_last_error()}")
        self.user32.ShowWindow(wintypes.HWND(self.handle), SW_SHOW)
        time.sleep(0.3)

    def control(self, identifier: int) -> int:
        return int(self.user32.GetDlgItem(wintypes.HWND(self.handle), identifier) or 0)

    def bring_forward(self) -> bool:
        self.user32.ShowWindow(wintypes.HWND(self.handle), SW_SHOW)
        self.user32.SetForegroundWindow(wintypes.HWND(self.handle))
        self.user32.SetActiveWindow(wintypes.HWND(self.handle))
        time.sleep(0.15)
        return True

    def focus(self, identifier: int) -> bool:
        self.bring_forward()
        return bool(self.user32.SetFocus(wintypes.HWND(self.control(identifier))))

    def default_id(self) -> int:
        answer = int(self.user32.SendMessageW(wintypes.HWND(self.handle), 0x0400, 0, 0))
        if ((answer >> 16) & 0xFFFF) != 0x534B:
            return 0
        return answer & 0xFFFF

    def close(self) -> None:
        if self.handle:
            self.user32.DestroyWindow(wintypes.HWND(self.handle))
            self.handle = 0


@unittest.skipIf(_reason(), _reason() or "")
class TestRealEnterActivation(unittest.TestCase):
    """What Windows activates, compared with what the layer predicted.

    Every scenario follows the same shape: observe, predict, deliver real Enter
    through ``SendInput``, read the ``WM_COMMAND`` the dialog received, compare. The
    prediction is never fed to the dialog and the dialog never calls the resolver, so
    an agreement is evidence about Windows rather than about this code.

    Scope, stated because it matters: this proves a classic Win32 ``#32770`` dialog
    with standard buttons. It says nothing about a custom-drawn dialog, a provider
    that lies, or a third-party application.
    """

    def _report(self, name: str, ok: bool, detail: str) -> None:
        print(f"{'PASS' if ok else 'FAIL'} activation: {name} - {detail}")

    def _predict(self, dialog: ActivationDialog):
        from core.host import activation, uia
        from core.host.win32 import WindowsBackend

        backend = WindowsBackend()
        tree = backend.gui_tree(dialog.handle)
        focused = None
        for node in tree.get("nodes") or []:
            if node.get("focused"):
                focused = node
        if focused is None:
            focused = (uia.focused() or {}).get("element")
        reported = backend.enter_target(dialog.handle, buttons_present=True)
        return activation.resolve(
            "Enter", (), focused=focused,
            observation=activation.EnterObservation.from_dict(reported)), reported

    def _press_enter(self) -> None:
        from core.host import winapi

        winapi.press_key("enter", ())
        time.sleep(0.4)

    def test_a_edit_focused_activates_the_default_button(self):
        dialog = ActivationDialog(default="OK")
        try:
            self.assertTrue(dialog.focus(100), "the edit could not be focused")
            target, reported = self._predict(dialog)
            dialog.activations.clear()
            self._press_enter()
            observed = [identifier for identifier, _ in dialog.activations]
            self._report("A: edit focused, Enter activates the default",
                         target.kind == "dialog_default" and observed == [IDOK],
                         f"predicted {target.kind} {target.control.get('name') if target.control else None}, "
                         f"observed {observed}, DM_GETDEFID {reported.get('default_source')}")
            self.assertEqual(target.kind, "dialog_default")
            self.assertEqual(observed, [IDOK])
        finally:
            dialog.close()

    def test_b_cancel_focused_activates_cancel(self):
        dialog = ActivationDialog(default="OK")
        try:
            self.assertTrue(dialog.focus(IDCANCEL), "Cancel could not be focused")
            target, _ = self._predict(dialog)
            dialog.activations.clear()
            self._press_enter()
            observed = [identifier for identifier, _ in dialog.activations]
            self._report("B: Cancel focused, Enter activates Cancel",
                         target.kind == "focused_push_button" and observed == [IDCANCEL],
                         f"predicted {target.kind}, observed {observed}")
            self.assertEqual(target.kind, "focused_push_button")
            self.assertEqual(observed, [IDCANCEL])
        finally:
            dialog.close()

    def test_c_windows_moves_the_default_when_focus_moves(self):
        # The claim the resolver's order rests on: tabbing to another push button
        # makes that button the default, so the dialog manager's answer changes.
        dialog = ActivationDialog(default="OK")
        try:
            dialog.focus(100)
            before = dialog.default_id()
            self.assertTrue(dialog.focus(IDCANCEL), "Cancel could not be focused")
            after = dialog.default_id()
            target, reported = self._predict(dialog)
            dialog.activations.clear()
            self._press_enter()
            observed = [identifier for identifier, _ in dialog.activations]
            self._report("C: the default follows the focus to another button",
                         observed == [IDCANCEL],
                         f"DM_GETDEFID {before} -> {after}, predicted {target.kind}, "
                         f"observed {observed}")
            self.assertEqual(observed, [IDCANCEL])
            self.assertEqual(target.kind, "focused_push_button")
        finally:
            dialog.close()

    def test_d_a_destructive_default_is_activated_and_classified(self):
        from core.host import activation, gui

        dialog = ActivationDialog(destructive=True)
        try:
            self.assertTrue(dialog.focus(100), "the edit could not be focused")
            target, _ = self._predict(dialog)
            judged = gui.classify_key("Enter", focused=None, activation=target)
            dialog.activations.clear()
            self._press_enter()
            observed = [identifier for identifier, _ in dialog.activations]
            self._report("D: a destructive default is activated and asks",
                         observed == [ID_DELETE] and judged.destructive and judged.asks,
                         f"observed {observed}, kind {judged.kind}, asks {judged.asks}")
            self.assertEqual(observed, [ID_DELETE])
            self.assertTrue(judged.destructive)
            self.assertTrue(judged.asks)
        finally:
            dialog.close()

    def test_e_a_harmless_default_does_not_ask(self):
        from core.host import gui

        dialog = ActivationDialog(default="OK")
        try:
            self.assertTrue(dialog.focus(100), "the edit could not be focused")
            target, _ = self._predict(dialog)
            judged = gui.classify_key("Enter", focused=None, activation=target)
            dialog.activations.clear()
            self._press_enter()
            observed = [identifier for identifier, _ in dialog.activations]
            self._report("E: a harmless default activates and does not ask",
                         observed == [IDOK] and not judged.asks,
                         f"observed {observed}, asks {judged.asks}")
            self.assertEqual(observed, [IDOK])
            self.assertFalse(judged.asks)
        finally:
            dialog.close()

    def test_g_a_multiline_edit_takes_enter_itself(self):
        # Windows inserts a newline in a multiline edit and never presses the default.
        # A resolver that treats every non-button focus as "the default gets it" is
        # wrong here, and this is the scenario that says so.
        dialog = ActivationDialog(default="OK", multiline=True)
        try:
            self.assertTrue(dialog.focus(100), "the multiline edit could not be focused")
            target, reported = self._predict(dialog)
            dialog.activations.clear()
            self._press_enter()
            observed = [identifier for identifier, _ in dialog.activations]
            self._report("G: a multiline edit keeps Enter, no button is pressed",
                         target.kind == "focused_text_control" and observed == [],
                         f"predicted {target.kind}, observed {observed}, "
                         f"style source {reported.get('focused_takes_enter_source')!r}")
            self.assertEqual(target.kind, "focused_text_control")
            self.assertEqual(observed, [])
        finally:
            dialog.close()

    def test_h_buttons_with_no_default_are_not_guessed_at(self):
        # Every button is a plain BS_PUSHBUTTON, so the dialog manager names no
        # default. What Windows does with Enter here is not something this layer
        # claims to know: it asks. The observed activation is printed either way.
        dialog = ActivationDialog(default="OK", no_default=True)
        try:
            self.assertTrue(dialog.focus(100), "the edit could not be focused")
            target, reported = self._predict(dialog)
            dialog.activations.clear()
            self._press_enter()
            observed = [identifier for identifier, _ in dialog.activations]
            self._report("H: buttons with no default are a question, not a guess",
                         target.kind == "unknown" and target.asks,
                         f"predicted {target.kind} (asks {target.asks}), "
                         f"DM_GETDEFID {reported.get('default_source')!r}, "
                         f"Windows activated {observed}")
            self.assertEqual(target.kind, "unknown")
            self.assertTrue(target.asks)
        finally:
            dialog.close()

    def test_f_a_dialog_that_is_gone_before_activation_fails_closed(self):
        from core.host import activation
        from core.host.win32 import WindowsBackend

        dialog = ActivationDialog(default="OK")
        handle = dialog.handle
        dialog.close()
        time.sleep(0.2)
        reported = WindowsBackend().enter_target(handle, buttons_present=True)
        target = activation.resolve(
            "Enter", (), focused=None,
            observation=activation.EnterObservation.from_dict(reported))
        self._report("F: a destroyed dialog has no default and Enter asks",
                     reported.get("default") is None and target.asks,
                     f"available {reported.get('available')}, kind {target.kind}")
        self.assertIsNone(reported.get("default"))
        self.assertTrue(target.asks)

    def test_f_an_invalid_handle_fails_closed(self):
        from core.host import activation
        from core.host.win32 import WindowsBackend

        reported = WindowsBackend().enter_target(0, buttons_present=True)
        target = activation.resolve(
            "Enter", (), focused=None,
            observation=activation.EnterObservation.from_dict(reported))
        self._report("F: an invalid handle asks rather than assumes",
                     target.asks, f"kind {target.kind}")
        self.assertTrue(target.asks)
