"""Real UI Automation and a real dialog manager, on a real Windows desktop.

Every other test of this layer uses a stand-in for the platform, and a stand-in proves
the wiring, never the platform. This module is the other half: it creates native
windows and a native dialog with ``CreateDialogIndirectParamW``, asks the real
``IUIAutomation`` and the real dialog manager about them, and prints one line per
check plus a single verdict.

It runs only on Windows, with comtypes installed, and only where there is an
interactive desktop - it has to give a control the focus, and a session nobody is
sitting at has no foreground window to give it to. The reason string says which of the
two is missing. A skip here is not a pass anywhere: the Phase 1 report lists these as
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

from core.host import grants, winapi
from tests import decisions

ON_WINDOWS = sys.platform == "win32"


def _apartment_now() -> str:
    """This thread's COM apartment, asked of ole32 without initialising anything.

    ``CoGetApartmentType`` reports what is already true and creates nothing, so it can
    be asked before any library that might initialise the thread - which is the only
    way to tell "this process started in an apartment" from "an import put it there".
    """
    if not ON_WINDOWS:
        return "not Windows"
    try:
        import ctypes as _ctypes

        kind = _ctypes.c_int(0)
        quality = _ctypes.c_int(0)
        code = int(_ctypes.WinDLL("ole32", use_last_error=True).CoGetApartmentType(
            _ctypes.byref(kind), _ctypes.byref(quality)))
        if code != 0:
            return f"none (0x{code & 0xFFFFFFFF:08X})"
        return {0: "sta", 1: "mta", 2: "none", 3: "main-sta"}.get(
            int(kind.value), f"type {int(kind.value)}")
    except Exception as exc:  # noqa: BLE001 - a diagnostic must never break the module
        return f"unknown ({type(exc).__name__}: {exc})"


#: Recorded before anything below can touch COM, so the next run can say who put this
#: thread in an apartment: the process, the automation library, or this module.
APARTMENT_AT_IMPORT = _apartment_now()

try:  # the automation client is optional; without it these tests cannot run
    import comtypes  # noqa: F401

    HAVE_COMTYPES = True
except Exception:  # noqa: BLE001
    HAVE_COMTYPES = False

APARTMENT_AFTER_COMTYPES = _apartment_now()


def _reason() -> str:
    """Why these checks cannot run here, asked of the layer that would run them.

    Not just "is comtypes importable": a machine where comtypes imports and its type
    library cannot be generated has no UI Automation either, and the honest answer is
    the layer's own reason rather than an error in the first check that touches it.
    """
    if not ON_WINDOWS:
        return "UI Automation is a Windows API; this is not Windows"
    if not HAVE_COMTYPES:
        return ("comtypes is not installed, so the automation client is not available: "
                "`pip install comtypes` on the machine that runs the acceptance")
    from core.host import uia

    return uia.available_reason() or ""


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
ID_DELETE = 200
WM_COMMAND = 0x0111
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_CHAR = 0x0102
WM_SYSKEYDOWN = 0x0104
ES_WANTRETURN = 0x00001000
WM_SYSKEYUP = 0x0105
WM_SETFOCUS = 0x0007
BN_CLICKED = 0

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
    # A DLGITEMTEMPLATE id is a WORD: -1 is the "no id" value and has to travel as
    # 0xFFFF, not as a signed -1, which struct refuses for "H". That refusal is what
    # stopped every activation dialog from being built on the first real Windows run.
    identity = 0xFFFF if int(identifier) < 0 else int(identifier)
    body = struct.pack("<I I h h h h H", style, 0, x, y, cx, cy, identity)
    body += struct.pack("<H", 0xFFFF) + struct.pack("<H", klass)  # class as an ordinal
    body += _wsz(text)
    body += struct.pack("<H", 0)  # no creation data
    return _pad(body)



def _harness_decision(operation: str):
    """The harness's own decision, recorded by the policy.

    The native suite drives a real desktop on purpose, so it says what it is doing in
    the same form the policy uses, and the policy records it. It is not a bypass:
    production code has no helper like this one, and it lives in the test tree.
    """
    return decisions.decision(operation)

class GUITHREADINFO(ctypes.Structure):
    """What a thread believes about its own windows, from GetGUIThreadInfo."""

    _fields_ = [("cbSize", wintypes.DWORD),
                ("flags", wintypes.DWORD),
                ("hwndActive", wintypes.HWND),
                ("hwndFocus", wintypes.HWND),
                ("hwndCapture", wintypes.HWND),
                ("hwndMenuOwner", wintypes.HWND),
                ("hwndMoveSize", wintypes.HWND),
                ("hwndCaret", wintypes.HWND),
                ("rcCaret", wintypes.RECT)]


def _template(title: str, items) -> bytes:
    """A DLGTEMPLATE with a menu-less, class-less dialog and its controls."""
    # DLGTEMPLATE is a DWORD style, a DWORD extended style, a WORD control count and
    # four shorts. The style was packed as a WORD, and WS_POPUP alone overflows that,
    # so the template could not be built at all.
    header = struct.pack("<I I H h h h h",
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
        self.kernel32.GetCurrentThreadId.restype = wintypes.DWORD
        self.creation_thread = int(self.kernel32.GetCurrentThreadId())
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

    def control_id_of(self, handle: int) -> int:
        """The dialog control id of a child window, as the dialog manager numbers it."""
        self.user32.GetDlgCtrlID.argtypes = [wintypes.HWND]
        self.user32.GetDlgCtrlID.restype = ctypes.c_int
        return int(self.user32.GetDlgCtrlID(wintypes.HWND(int(handle))) or 0)

    def control_text(self, handle: int) -> str:
        self.user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        buffer = ctypes.create_unicode_buffer(256)
        self.user32.GetWindowTextW(wintypes.HWND(int(handle)), buffer, 256)
        return buffer.value or ""

    def control_id_by_caption(self, caption: str) -> int:
        """The id of the dialog control whose caption is this, or 0."""
        wanted = str(caption or "").strip().casefold()
        for identifier in (100, IDOK, IDCANCEL, ID_DELETE):
            if wanted and self.control_text(self.control(identifier)).strip().casefold() == wanted:
                return identifier
        return 0

    def focused_handle(self) -> int:
        """The window handle Windows itself says has the keyboard focus."""
        self.user32.GetFocus.restype = wintypes.HWND
        return int(self.user32.GetFocus() or 0)

    def focused_control_id(self) -> int:
        """The control id of the focused window, as the dialog manager numbers it."""
        focused = self.focused_handle()
        return self.control_id_of(focused) if focused else 0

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


def assert_an_existing_apartment_is_used_and_not_owned(case, uia):
    """Every claim the acceptance test reports is an assertion, each with its invariant.

    The test used to print "used and not owned" and assert only that the call succeeded,
    so an apartment this module had initialised itself, or one that did not exist before
    the call, would print FAIL and pass. The module is a parameter so the same checks can
    be driven with an apartment whose answers are wrong, which is how the mutation proof
    in `tests/test_phase1_activation.py` shows these assertions bite.
    """
    kind_before, _ = uia._apartment_type()
    owned_before = uia._state().owned
    case.assertIn(kind_before, ("sta", "mta"),
                  "this thread had no COM apartment before ensure_apartment(); the "
                  "check needs one that already exists")
    case.assertFalse(owned_before,
                     "this module already owned an apartment before the call, so the "
                     "check cannot show it leaves someone else's alone")
    ok, reason = uia.ensure_apartment()
    case.assertTrue(ok, f"ensure_apartment() refused an existing apartment: {reason}")
    case.assertEqual(kind_before, "sta",
                     "UI Automation is used only from a single-threaded apartment")
    case.assertFalse(uia._state().owned,
                     "the module claimed ownership of an apartment it did not create")
    case.assertEqual(uia._apartment_type()[0], kind_before,
                     "the apartment model changed under the check")
    return kind_before, reason


def assert_a_finished_thread_leaves_this_thread_untouched(case, uia, run_worker):
    """The worker held an apartment of its own, and its thread left this one untouched.

    `run_worker()` returns the worker thread's own record: `{"kind": ..., "owned": ...}`
    read on that thread while it is alive. A worker that never initialised an apartment
    proves nothing about a worker's cleanup, so that is asserted too - it was the state
    that got past the first version of this check.
    """
    kind_before, _ = uia._apartment_type()
    owned_before = uia._state().owned
    seen = run_worker()
    case.assertNotIn("error", seen, seen.get("error"))
    case.assertIn("result", seen, "the worker thread produced no result")
    worker = seen["result"]
    case.assertIn(worker.get("kind"), ("sta", "mta"),
                  "the worker thread never held a COM apartment, so this check proves "
                  "nothing about a worker's cleanup")
    case.assertTrue(worker.get("owned"),
                    "the worker thread did not initialise an apartment of its own, so "
                    "there was nothing for its thread to leave behind")
    case.assertEqual(uia._apartment_type()[0], kind_before,
                     "the worker thread changed this thread's apartment model")
    case.assertEqual(uia._state().owned, owned_before,
                     "the worker thread changed this thread's ownership")
    ok, reason = uia.ensure_apartment()
    case.assertTrue(ok, f"this thread's apartment is not usable afterwards: {reason}")
    return seen, reason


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
        created = threading.Event()
        compared = threading.Event()

        def work():
            # The interpreter initialises COM for the threads it creates, so this thread
            # may already have an apartment; the test establishes the one it needs and
            # gives the thread back the one it had.
            kind, _ = uia._apartment_type()
            dropped = 0
            while kind in ("sta", "mta") and dropped < 8:
                uia._co_uninitialize()
                dropped += 1
                kind, _ = uia._apartment_type()
            try:
                # The object stays on the thread that made it, and it stays alive until
                # the caller has compared identities: an object freed first could let
                # the next allocation reuse its address, which is how a test that
                # compares dead ids passes for the wrong reason.
                obj = uia._automation()
                seen["object_id"] = id(obj)
                created.set()
                compared.wait(30)
            except Exception as exc:  # noqa: BLE001 - the reason is the result
                seen["error"] = str(exc)
            finally:
                created.set()
                uia.release_thread()
                for _ in range(dropped):
                    uia._coinitialize_ex()

        thread = threading.Thread(target=work)
        thread.start()
        self.assertTrue(created.wait(30), "the worker never created its object")
        try:
            mine = uia._automation()
            self.assertNotIn("error", seen, seen.get("error"))
            self.assertNotEqual(seen.get("object_id"), id(mine),
                                "two threads share one apartment-bound object")
        finally:
            compared.set()
            thread.join(timeout=30)
        self._report("a second thread initialises its own apartment", True,
                     "one object per thread, both alive while compared")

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

    def test_a_focused_push_button_does_not_take_enter_from_the_default(self):
        # The rule this replaced said Windows gives Enter to the focused push button.
        # The eighth run showed it does not: with Cancel focused and OK the default, a
        # real Enter activated OK. This asks the platform the same question and requires
        # the corrected answer.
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
        self._report("Enter with Cancel focused resolves to the dialog's default, not "
                     "to the focused button",
                     target is not None and target.kind == activation.FROM_DIALOG_DEFAULT
                     and (target.control or {}).get("name") == "OK",
                     f"{target.kind if target else None} "
                     f"{(target.control or {}).get('name') if target else None}")
        self.assertEqual(target.kind, activation.FROM_DIALOG_DEFAULT)
        self.assertEqual((target.control or {}).get("name"), "OK")
        self.assertEqual((target.focused or {}).get("name"), "Cancel",
                         "the focused button is still recorded, it is just not the target")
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
        self.assertFalse(tree.get("available"))
        # The backend refuses to answer for a window that is not there, and the
        # decision above it asks. Same shape as the invalid-handle scenario.
        from core.host.errors import TargetNotFound

        with self.assertRaises(TargetNotFound):
            WindowsBackend().enter_target(0, buttons_present=True)
        target = activation.resolve(
            "Enter", (), focused=None,
            observation=activation.EnterObservation(
                available=False, buttons_present=True,
                reason="there is no window with handle 0"))
        self._report("nothing could be asked, so Enter is not assumed safe",
                     target.asks, f"{target.kind}")
        self.assertTrue(target.asks)

    def test_a_dialog_that_is_destroyed_before_the_check_is_not_answered_for(self):
        from core.host.win32 import WindowsBackend

        doomed = NativeDialog(title="sovereign-twin short-lived dialog")
        handle = doomed.handle
        doomed.close()
        time.sleep(0.2)
        # The backend refuses a handle that no longer names a window; what must not
        # happen is a stale default reported as if the dialog were still there.
        from core.host.errors import TargetNotFound

        with self.assertRaises(TargetNotFound):
            WindowsBackend().enter_target(handle, buttons_present=True)
        from core.host import activation

        target = activation.resolve(
            "Enter", (), focused=None,
            observation=activation.EnterObservation(
                available=False, buttons_present=True,
                reason=f"there is no window with handle {handle}"))
        self._report("a dialog that is gone is refused, and the decision asks",
                     target.asks, f"kind {target.kind}")
        self.assertTrue(target.asks)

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


class ActivationDialog:
    """A real dialog that records which control Windows actually activated.

    The point of this class is that nothing here calls the layer's resolver or
    invokes a button's callback. It creates a native dialog, the test gives a control
    the focus, and then **real keyboard input** - ``SendInput``, the same call the
    product uses - is delivered to the foreground window. The dialog procedure
    records the ``WM_COMMAND`` Windows sends, which is Windows saying which control
    it activated.
    """

    last_send_count = 0     # how many events the last delivery handed to the OS
    last_delivery = {}      # the same, plus the windows and threads it happened in

    def __init__(self, *, default: str = "OK", destructive: bool = False,
                 no_default: bool = False, multiline: bool = False,
                 want_return: bool = True):
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.activations = []      # BN_CLICKED only: a button was pressed
        self.commands = []         # every WM_COMMAND, notifications included
        self.focused_id = 0        # the control the test last focused
        self.attached = False      # whether bring_forward attached the input queues
        self.dialog_thread = 0     # the thread that owns this dialog
        self.dialog_process = 0    # the process that owns it
        self.trace = []            # every message the dialog or its focused control saw
        self.control_hwnd = 0      # the focused control being traced, if any
        self.control_previous = 0  # its own window procedure
        self.pump_thread = 0       # the thread the last pump ran on
        self.creation_thread = 0   # the thread that created the dialog
        self.proc_thread = 0       # the thread the dialog procedure first ran on
        self.peek_thread = 0       # the thread that called PeekMessage
        self.dispatch_thread = 0   # the thread that called DispatchMessage
        self.navigated = 0         # messages IsDialogMessage handled as dialog input
        self.dispatched = 0        # how many messages the last pump dispatched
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

        self.keys = []

        # "Cancel" is the second half of the matrix: a dialog whose default really is
        # Cancel, so the focus and the default agree and a resolver that returned the
        # focused control instead of the default would answer the same. The style alone
        # is not enough - Windows gives a fresh dialog the first push button as its
        # default - so DM_SETDEFID below makes the dialog manager say Cancel as well.
        default_is_cancel = str(default or "").strip().casefold() == "cancel"

        def proc(hwnd, message, wparam, lparam):
            try:
                return _dialog_proc(self, hwnd, message, wparam, lparam)
            except BaseException:  # noqa: BLE001 - a window procedure always answers
                return 0

        def _dialog_proc(self, hwnd, message, wparam, lparam):
            thread = int(self.kernel32.GetCurrentThreadId())
            if not self.proc_thread:
                self.proc_thread = thread
            if len(self.trace) < 400:
                self.trace.append({"at": round(time.monotonic(), 4),
                                   "thread": thread,
                                   "hwnd": int(hwnd or 0),
                                   "msg": int(message),
                                   "wparam": int(wparam or 0),
                                   "lparam": int(lparam or 0)})
            if message in (WM_KEYDOWN, WM_CHAR, WM_SYSKEYDOWN):
                self.keys.append((message, int(wparam), thread))
                return 0
            if message == WM_COMMAND:
                # LOWORD(wParam) is the control id, HIWORD(wParam) the notification. A
                # button press is BN_CLICKED (0); an edit reports EN_CHANGE and
                # EN_UPDATE through the same message, and recording those as
                # activations would read "the edit told the dialog its text changed" as
                # "a button was pressed" - which is how a multiline edit looked like it
                # had activated itself.
                identifier = int(wparam) & 0xFFFF
                notification = (int(wparam) >> 16) & 0xFFFF
                self.commands.append((identifier, notification))
                if notification == 0:
                    self.activations.append((identifier, notification))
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
                  # ES_WANTRETURN is what makes a multiline edit keep Enter. Without it
                  # Windows hands Enter to the default button however multiline the edit
                  # is, which is what scenario G recorded: the fixture was wrong, not the
                  # resolver's rule about a focused text control.
                  | (ES_MULTILINE | WS_VSCROLL | (ES_WANTRETURN if want_return else 0)
                     if multiline else 0)),
            _item(ID_DELETE if destructive else IDOK, 0x0080,
                  "Delete" if destructive else "OK", 30, 150, 80, 26,
                  WS_CHILD | WS_VISIBLE | WS_TABSTOP
                  | (BS_PUSHBUTTON if no_default or default_is_cancel
                     else BS_DEFPUSHBUTTON)),
            _item(IDCANCEL, 0x0080, "Cancel", 130, 150, 80, 26,
                  WS_CHILD | WS_VISIBLE | WS_TABSTOP
                  | (BS_DEFPUSHBUTTON if default_is_cancel and not no_default
                     else BS_PUSHBUTTON)),
            _item(IDOK if destructive else ID_DELETE, 0x0080,
                  "OK" if destructive else "Delete", 230, 150, 80, 26,
                  WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON),
        ]
        self.default_control_id = 0 if no_default else (
            IDCANCEL if default_is_cancel else (ID_DELETE if destructive else IDOK))
        raw = _template(title, items)
        self.template = ctypes.create_string_buffer(raw, len(raw))
        self.kernel32.GetCurrentThreadId.restype = wintypes.DWORD
        self.creation_thread = int(self.kernel32.GetCurrentThreadId())
        self.handle = int(self.user32.CreateDialogIndirectParamW(
            self.kernel32.GetModuleHandleW(None),
            ctypes.cast(self.template, ctypes.c_void_p), None, self.proc, 0) or 0)
        if not self.handle:
            raise OSError(f"the dialog could not be created: {ctypes.get_last_error()}")
        if default_is_cancel:
            # DM_SETDEFID: the dialog manager's own answer, which is what the layer
            # reads. The style above is for the user's eye and for DefDlgProc.
            self.user32.SendMessageW(wintypes.HWND(self.handle), 0x0402, IDCANCEL, 0)
        if no_default:
            # Windows gives a fresh dialog a default button whether or not one carries
            # BS_DEFPUSHBUTTON, so a fixture that only omits the style still answers
            # DM_GETDEFID with the first push button. Clearing it is what makes the
            # dialog genuinely have none - and it has to be cleared after the dialog
            # exists, which is why it is here and not beside the styles.
            self.user32.SendMessageW(wintypes.HWND(self.handle), 0x0401, 0, 0)
        self.user32.ShowWindow(wintypes.HWND(self.handle), SW_SHOW)
        time.sleep(0.3)
        self.pump(0.3)

    def control(self, identifier: int) -> int:
        return int(self.user32.GetDlgItem(wintypes.HWND(self.handle), identifier) or 0)

    def bring_forward(self) -> bool:
        """Make this dialog the window that input is delivered to, and say whether it is.

        ``SetForegroundWindow`` can be refused, and a refused call still returns without
        an error, so the answer is read back rather than assumed. The input queues are
        attached first: a thread that does not own the foreground window cannot focus or
        type into it, which is why a key can be sent and never arrive.
        """
        user32 = self.user32
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND,
                                                    ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
        user32.AttachThreadInput.restype = wintypes.BOOL
        # GetCurrentThreadId is exported by kernel32, not user32. Asking user32 raises
        # AttributeError on Windows, which turned every activation scenario in the
        # fourth run into an error before it could press anything.
        self.kernel32.GetCurrentThreadId.restype = wintypes.DWORD

        owner = wintypes.DWORD()
        # The return value is the thread that owns the window; the out parameter is the
        # process. AttachThreadInput takes a thread id, so passing the process id made
        # every attach fail silently and "attached" always False.
        owner_thread = int(user32.GetWindowThreadProcessId(
            wintypes.HWND(self.handle), ctypes.byref(owner)) or 0)
        self.dialog_thread = owner_thread
        self.dialog_process = int(owner.value)
        mine = int(self.kernel32.GetCurrentThreadId())
        attached = False
        if owner_thread and owner_thread != mine:
            attached = bool(user32.AttachThreadInput(wintypes.DWORD(mine),
                                                     wintypes.DWORD(owner_thread),
                                                     wintypes.BOOL(True)))
        self.attached = bool(attached)
        try:
            user32.ShowWindow(wintypes.HWND(self.handle), SW_SHOW)
            user32.SetForegroundWindow(wintypes.HWND(self.handle))
            user32.SetActiveWindow(wintypes.HWND(self.handle))
            # Activating a window can move the focus inside it, and a key goes to
            # whatever has the focus, not to whatever the test focused a moment ago.
            if self.focused_id:
                user32.SetFocus(wintypes.HWND(self.control(self.focused_id)))
        finally:
            if attached:
                user32.AttachThreadInput(wintypes.DWORD(mine),
                                         wintypes.DWORD(owner_thread),
                                         wintypes.BOOL(False))
        time.sleep(0.15)
        return self.foreground()

    def focus(self, identifier: int) -> bool:
        """Focus one control and remember it, so bringing the dialog forward keeps it."""
        self.focused_id = int(identifier)
        self.bring_forward()
        return bool(self.user32.SetFocus(wintypes.HWND(self.control(identifier))))

    def control_id_of(self, handle: int) -> int:
        """The dialog control id of a child window, as the dialog manager numbers it."""
        self.user32.GetDlgCtrlID.argtypes = [wintypes.HWND]
        self.user32.GetDlgCtrlID.restype = ctypes.c_int
        return int(self.user32.GetDlgCtrlID(wintypes.HWND(int(handle))) or 0)

    def control_text(self, handle: int) -> str:
        self.user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        buffer = ctypes.create_unicode_buffer(256)
        self.user32.GetWindowTextW(wintypes.HWND(int(handle)), buffer, 256)
        return buffer.value or ""

    def control_id_by_caption(self, caption: str) -> int:
        """The id of the dialog control whose caption is this, or 0."""
        wanted = str(caption or "").strip().casefold()
        for identifier in (100, IDOK, IDCANCEL, ID_DELETE):
            if wanted and self.control_text(self.control(identifier)).strip().casefold() == wanted:
                return identifier
        return 0

    def focused_handle(self) -> int:
        """The window handle Windows itself says has the keyboard focus."""
        self.user32.GetFocus.restype = wintypes.HWND
        return int(self.user32.GetFocus() or 0)

    def focused_control_id(self) -> int:
        """The control id of the focused window, as the dialog manager numbers it."""
        focused = self.focused_handle()
        return self.control_id_of(focused) if focused else 0

    def foreground(self) -> bool:
        """Whether this dialog is the window the input queue will deliver keys to."""
        self.user32.GetForegroundWindow.restype = wintypes.HWND
        return int(self.user32.GetForegroundWindow() or 0) == int(self.handle)

    def pump(self, seconds: float = 0.5) -> None:
        """Dispatch this thread's messages, so the dialog procedure actually runs.

        A dialog created with ``CreateDialogIndirectParamW`` has a window procedure but
        no message loop of its own: ``WM_COMMAND`` is only delivered when the thread
        pumps. Without this the dialog records no activation at all, and every scenario
        reads "observed []" against a correct prediction - which is what the first
        Windows runs showed.
        """
        message = wintypes.MSG()
        dispatched = 0
        navigated = 0
        self.pump_thread = int(self.kernel32.GetCurrentThreadId())
        end = time.monotonic() + float(seconds)
        while time.monotonic() < end:
            self.peek_thread = int(self.kernel32.GetCurrentThreadId())
            while self.user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
                # A modeless dialog created with CreateDialogIndirectParamW has no
                # message loop of its own, and its keyboard behaviour - Enter pressing
                # the default button, Tab moving the focus - lives in IsDialogMessage,
                # not in DefDlgProc. Without this the keys arrive, are dispatched, and
                # do nothing: no WM_COMMAND, no focus change, exactly what the sixth
                # run recorded.
                if self.user32.IsDialogMessageW(wintypes.HWND(self.handle),
                                                ctypes.byref(message)):
                    navigated += 1
                    dispatched += 1
                    continue
                self.dispatch_thread = int(self.kernel32.GetCurrentThreadId())
                self.user32.TranslateMessage(ctypes.byref(message))
                self.user32.DispatchMessageW(ctypes.byref(message))
                dispatched += 1
            time.sleep(0.02)
        self.navigated = navigated
        # "no message arrived" and "messages arrived and nothing was dispatched" are
        # different failures, and this number is what tells them apart.
        self.dispatched = dispatched

    def default_id(self) -> int:
        answer = int(self.user32.SendMessageW(wintypes.HWND(self.handle), 0x0400, 0, 0))
        if ((answer >> 16) & 0xFFFF) != 0x534B:
            return 0
        return answer & 0xFFFF

    def close(self) -> None:
        if self.handle:
            self.user32.DestroyWindow(wintypes.HWND(self.handle))
            self.handle = 0


def predicted_control(target, dialog, reported):
    """The id and caption of the control the **resolver** says Enter would press.

    The id is derived from the control the resolver named - ``target.control`` - and
    not from the platform's own answer to a different question. That distinction is
    the whole point: reading ``reported["default"]["control_id"]`` compares the
    platform with itself, and a resolver that returned the right kind and the wrong
    control would still pass.

    Three sources for the id, in order, all keyed to the resolver's answer:

    * the node's own ``control_id`` (the dialog manager sets it on the default button);
    * the node's native handle, through ``GetDlgCtrlID``;
    * the caption of the node, matched against the dialog's controls.

    A node that carries none of those yields 0, which no activation equals - so an
    unidentifiable prediction fails the comparison rather than passing it.
    """
    if target is None or target.asks:
        return None, ""
    node = dict(target.control or {})
    caption = str(node.get("name") or "")
    if not node:
        return None, caption
    identifier = int(node.get("control_id") or 0)
    if not identifier:
        handle = int(node.get("handle") or 0)
        if handle:
            identifier = dialog.control_id_of(handle)
    if not identifier and caption:
        identifier = dialog.control_id_by_caption(caption)
    return int(identifier or 0), caption


@unittest.skipIf(_reason(), _reason() or "")
class TestRealEnterActivation(unittest.TestCase):
    """What Windows activates, compared with the exact control the layer predicted.

    Every scenario follows the same shape: observe, predict, deliver real Enter through
    ``SendInput``, read the ``WM_COMMAND`` the dialog received, and compare **the
    control ids** - not the category. A test that only checks "the resolver said
    dialog_default" proves the resolver's opinion; comparing the id the resolver named
    with the id Windows reported proves the claim.

    The predicted control's id comes from the platform rather than from the prediction's
    wording: the dialog manager's answer carries the control id for a default button,
    and ``GetDlgCtrlID(GetFocus())`` gives the id of the focused push button. The
    activated id is what the dialog's own window procedure recorded.

    Scope: a classic Win32 ``#32770`` dialog with standard controls. It says nothing
    about a custom-drawn dialog, a provider that lies, or a third-party application.
    """

    def _report(self, name: str, ok: bool, detail: str) -> None:
        print(f"{'PASS' if ok else 'FAIL'} activation: {name} - {detail}")

    def _observe(self, dialog):
        from core.host import activation, gui as gui_module, uia
        from core.host.win32 import WindowsBackend

        backend = WindowsBackend()
        tree = backend.gui_tree(dialog.handle)
        focused = None
        for node in tree.get("nodes") or []:
            if node.get("focused"):
                focused = node
        focused_handle = 0
        if focused is None:
            found = uia.focused() or {}
            focused = found.get("element")
            focused_handle = int(found.get("window_handle") or 0)
        reported = backend.enter_target(dialog.handle, buttons_present=True)
        observation = activation.EnterObservation.from_dict(reported)
        buttons = gui_module.buttons_with_dialog(tree.get("nodes") or [])
        # Kept for the report lines, so a run can say what the resolver was told and what
        # it decided instead of only what the platform answered. No assertion reads these.
        self.last_observation = observation
        self.last_buttons = buttons
        self.last_tree = tree
        target = activation.resolve(
            "Enter", (), focused=focused,
            observation=observation,
            # The same buttons production passes, so this measures the call production
            # makes rather than a call it never makes.
            buttons=buttons)
        return target, reported, focused_handle

    def _predicted_control(self, dialog, target, reported, focused_handle):
        return predicted_control(target, dialog, reported)

    def _state(self, dialog) -> dict:
        """One instant of the dialog, observed rather than assumed.

        The focused window handle, its dialog control id, the default the dialog
        manager reports, and the control the production resolver predicts - recorded
        the same way before and after a navigation, so the test can say what Windows
        did instead of what it is expected to do.
        """
        target, reported, focused_handle = self._observe(dialog)
        predicted, caption = self._predicted_control(dialog, target, reported,
                                                     focused_handle)
        return {"focus_handle": dialog.focused_handle(),
                "focus": dialog.focused_control_id(),
                "default": dialog.default_id(),
                "predicted": predicted,
                "caption": caption,
                "kind": getattr(target, "kind", "")}

    MESSAGE_NAMES = {0x0100: "WM_KEYDOWN", 0x0101: "WM_KEYUP", 0x0102: "WM_CHAR",
                     0x0104: "WM_SYSKEYDOWN", 0x0105: "WM_SYSKEYUP",
                     0x0111: "WM_COMMAND", 0x0110: "WM_INITDIALOG",
                     0x0007: "WM_SETFOCUS", 0x0008: "WM_KILLFOCUS",
                     0x0006: "WM_ACTIVATE", 0x0086: "WM_NCACTIVATE",
                     0x000f: "WM_PAINT", 0x001c: "WM_ACTIVATEAPP",
                     0x0046: "WM_WINDOWPOSCHANGED"}

    def _print_trace(self, dialog, label: str, since: float = 0.0) -> None:
        """Print the dialog's message timeline, and what each entry proves.

        A count says something happened; a timeline says what, in what order, on which
        thread, and whether it followed the injection. The three things that look alike
        from outside - a key arriving, a button being activated by it, and a control
        notification - are separated by message id and notification code, and the
        entries before the injection are shown so nothing is credited to the key.
        """
        print(f"TRACE {label}: the dialog procedure, in order")
        for entry in dialog.trace:
            name = self.MESSAGE_NAMES.get(entry["msg"], f"0x{entry['msg']:04X}")
            extra = ""
            if entry["msg"] == WM_COMMAND:
                notification = (entry["wparam"] >> 16) & 0xFFFF
                extra = (f" id {entry['wparam'] & 0xFFFF} "
                         f"notification 0x{notification:04X}")
            elif entry["msg"] in (0x0100, 0x0101, 0x0102):
                extra = f" vk 0x{entry['wparam']:02X} lparam 0x{entry['lparam']:08X}"
            after = "after the injection" if entry["at"] >= since else "before it"
            window = entry.get("window", "dialog")
            print(f"  t+{entry['at']:.4f} thread {entry['thread']} "
                  f"hwnd {entry['hwnd']} {window} {name}{extra} ({after})")
        print(f"TRACE {label}: end")

    def _trace_focused_control(self, dialog) -> int:
        """Record the messages the focused control receives, and return its handle.

        The dialog procedure never sees a key that a child control owns, so a trace of
        the dialog alone cannot show that the injected key arrived - it can only show
        what came out the other end. This subclasses the focused child for the duration
        of one delivery, records what it receives, and chains to its own procedure so the
        control still behaves exactly as it did.
        """
        user32 = dialog.user32
        user32.GetFocus.restype = wintypes.HWND
        focused = int(user32.GetFocus() or 0)
        if not focused or focused == int(dialog.handle):
            return 0
        user32.CallWindowProcW.restype = ctypes.c_void_p
        user32.CallWindowProcW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT,
                                           wintypes.WPARAM, wintypes.LPARAM]
        setter = getattr(user32, "SetWindowLongPtrW", None) or user32.SetWindowLongW
        setter.restype = ctypes.c_void_p
        setter.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]

        def control_proc(hwnd, message, wparam, lparam):
            # A Python exception must never escape a window procedure: ctypes turns it
            # into "Exception ignored on converting result", the window gets a garbage
            # return value, and the instrumentation changes the behaviour it measures.
            # Everything is inside the guard and every path returns an integer.
            try:
                if len(dialog.trace) < 400:
                    dialog.trace.append({"at": round(time.monotonic(), 4),
                                         "thread": int(dialog.kernel32.GetCurrentThreadId()),
                                         "hwnd": int(hwnd or 0),
                                         "msg": int(message),
                                         "wparam": int(wparam or 0),
                                         "lparam": int(lparam or 0),
                                         "window": "control"})
                previous = dialog.control_previous
                if previous:
                    return int(user32.CallWindowProcW(previous, hwnd, message,
                                                      wparam, lparam) or 0)
                # No previous procedure to chain to: the control is on its own, and
                # letting Windows handle it is better than calling through a null
                # pointer, which is what raised TypeError inside this callback before.
                return int(user32.DefWindowProcW(hwnd, message, wparam, lparam) or 0)
            except BaseException:  # noqa: BLE001 - a callback must always answer
                return 0

        dialog.control_proc = _WNDPROC(control_proc)
        previous = setter(wintypes.HWND(focused), -4,   # GWLP_WNDPROC
                          ctypes.cast(dialog.control_proc, ctypes.c_void_p))
        dialog.control_previous = int(previous or 0)
        if not dialog.control_previous:
            # Recorded rather than hidden: a trace with no chain is a trace of a control
            # that will not behave as it did before, and the scenario has to know.
            self.control_trace_note = "no previous procedure"
        dialog.control_hwnd = focused
        return focused

    def _stop_tracing_control(self, dialog) -> None:
        if not getattr(dialog, "control_hwnd", 0) or not getattr(dialog,
                                                                 "control_previous", 0):
            dialog.control_hwnd = 0
            return
        setter = getattr(dialog.user32, "SetWindowLongPtrW", None) or dialog.user32.SetWindowLongW
        setter.restype = ctypes.c_void_p
        setter.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
        setter(wintypes.HWND(dialog.control_hwnd), -4, dialog.control_previous)
        dialog.control_hwnd = 0

    def _thread_facts(self, dialog) -> dict:
        """The thread that owns the dialog and the thread doing the injecting.

        A key goes to the input queue of the thread that owns the foreground window. If
        that is not the thread calling ``SendInput`` the events are still delivered, but
        knowing which is which is what separates "the key never went in" from "the key
        went in somewhere else".
        """
        user32 = dialog.user32
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND,
                                                    ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        owner = wintypes.DWORD()
        # The return value is the thread that owns the window; the out parameter is the
        # process. Reading the wrong one made the sixth run's record look like the dialog
        # lived on another thread, which is the opposite of what it says.
        dialog_thread = int(user32.GetWindowThreadProcessId(
            wintypes.HWND(dialog.handle), ctypes.byref(owner)) or 0)
        # kernel32 owns this one; asking user32 for it raises AttributeError on Windows,
        # which is how every activation scenario became an error.
        dialog.kernel32.GetCurrentThreadId.restype = wintypes.DWORD
        return {"dialog_thread": dialog_thread,
                "dialog_process": int(owner.value),
                "creation_thread": int(dialog.creation_thread),
                "proc_thread": int(dialog.proc_thread),
                "peek_thread": int(dialog.peek_thread),
                "dispatch_thread": int(dialog.dispatch_thread),
                "pump_thread": int(dialog.pump_thread),
                "injecting_thread": int(dialog.kernel32.GetCurrentThreadId()),
                # SendInput records the thread that called it, inside the call.
                "send_thread": int(__import__("core.host.winapi", fromlist=["x"])
                                   .last_send.get("thread", 0))}

    def _gui_thread_focus(self, dialog) -> dict:
        """The focus as the dialog's own thread records it, not as we assume it.

        ``GetFocus`` answers for the calling thread; ``GetGUIThreadInfo`` answers for a
        thread by id, which is the only way to see what the dialog's thread believes has
        the keyboard focus at the moment the key is injected.
        """
        user32 = dialog.user32
        user32.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(GUITHREADINFO)]
        user32.GetGUIThreadInfo.restype = wintypes.BOOL
        info = GUITHREADINFO()
        info.cbSize = ctypes.sizeof(GUITHREADINFO)
        thread = int(dialog.dialog_thread)
        if not thread or not user32.GetGUIThreadInfo(wintypes.DWORD(thread),
                                                     ctypes.byref(info)):
            return {"thread_focus": 0, "thread_active": 0}
        return {"thread_focus": int(info.hwndFocus or 0),
                "thread_active": int(info.hwndActive or 0)}

    def _foreground_handle(self, dialog) -> int:
        dialog.user32.GetForegroundWindow.restype = wintypes.HWND
        return int(dialog.user32.GetForegroundWindow() or 0)

    def _deliver(self, key: str, seconds: float, dialog=None) -> int:
        """Press one key, record what happened, and always put the control back.

        One path for both keys, because the two drifted apart: the Tab delivery did not
        trace the focused control and did not restore it on failure, so the scenario
        whose whole point is focus movement had no control entries, and a raise inside
        the pump left a Python callback installed as a window procedure.
        """
        from core.host import winapi

        before = self._foreground_handle(dialog) if dialog is not None else 0
        sent = 0
        try:
            if dialog is not None:
                dialog.bring_forward()
                # Read back before anything is injected. A key goes to whatever holds the
                # foreground, and inside a full test process another window can take it -
                # that is what made the A scenario see no WM_COMMAND at all while the same
                # check passed standalone. Failing here names the reason; failing on the
                # comparison below reports a diff and says nothing about why.
                if not dialog.foreground():
                    self.fail(
                        "the dialog is not the foreground window before the injection: "
                        f"the foreground is {self._foreground_handle(dialog)}, the dialog "
                        f"is {int(dialog.handle)}, so a key sent now would go to another "
                        "window and this scenario would prove nothing")
                self._trace_focused_control(dialog)
            # The harness is the approval path here: it says out loud that this press
            # is the one it means to make, instead of inheriting the right by holding
            # the module. A dispatch that cannot name its own grant is refused.
            sent = winapi.press_key(key, (), grant=grants.mint(
                _harness_decision("key.press"), operation="key.press"))
            after = self._foreground_handle(dialog) if dialog is not None else 0
            self.last_send_count = sent
            # Read from the module that made the call: the error code belongs to
            # SendInput, and asking for it later would report whichever call came last.
            self.last_delivery = {
                "key": key, "sent": sent,
                "requested": int(winapi.last_send["requested"]),
                "last_error": int(winapi.last_send["error"]),
                "foreground_before": before,
                "foreground_after": after,
                "attached": bool(getattr(dialog, "attached", False)),
                "dialog": int(dialog.handle) if dialog is not None else 0,
                "focused": dialog.focused_handle() if dialog is not None else 0,
                "focus_id": dialog.focused_control_id() if dialog is not None else 0,
                "focus_before": (self._gui_thread_focus(dialog)
                                 if dialog is not None else {}),
                **(self._thread_facts(dialog) if dialog is not None else {})}
            # The pump is inside the trace, because the key is processed while the
            # thread dispatches, not while SendInput returns.
            if dialog is not None:
                dialog.pump(seconds)
                self.last_delivery["focus_after"] = self._gui_thread_focus(dialog)
                self.last_delivery["focus_id_after"] = int(dialog.focused_control_id())
                self.last_delivery["dispatched"] = int(dialog.dispatched)
                self.last_delivery["navigated"] = int(dialog.navigated)
            else:
                time.sleep(seconds)
        finally:
            # Restored however the delivery ended: a Python callback left installed as a
            # window procedure crashes the process when it is collected.
            if dialog is not None:
                self._stop_tracing_control(dialog)
        return sent

    def _deliver_enter(self, dialog=None) -> int:
        """Press Enter, and record what the OS accepted and where the focus was."""
        return self._deliver("enter", 0.6, dialog)

    def _deliver_tab(self, dialog=None) -> int:
        """Press Tab, and record what the OS accepted and where the focus was."""
        return self._deliver("tab", 0.4, dialog)

    def test_a_edit_focused_activates_the_predicted_default(self):
        dialog = ActivationDialog(default="OK")
        try:
            self.assertTrue(dialog.focus(100), "the edit could not be focused")
            target, reported, focused_handle = self._observe(dialog)
            predicted, caption = self._predicted_control(dialog, target, reported,
                                                         focused_handle)
            dialog.activations.clear()
            dialog.trace.clear()
            sent_at = time.monotonic()
            self._deliver_enter(dialog)
            self._print_trace(dialog, "A", sent_at)
            observed = [identifier for identifier, _ in dialog.activations]
            self._report("A: edit focused, Enter activates the predicted default",
                         observed == [predicted] and predicted == IDOK,
                         f"predicted id {predicted} ({caption!r}), observed {observed}, "
                         f"kind {target.kind}, dialog foreground {dialog.foreground()}, delivery {self.last_delivery}, events sent {self.last_send_count}, keys seen {dialog.keys}")
            self.assertEqual(predicted, IDOK)
            # Nothing arriving is not a wrong prediction: it is a key that did not land,
            # and the two are reported apart so a red run says which one it was.
            self.assertTrue(
                observed,
                "the dialog received no WM_COMMAND at all, so the key did not land: "
                f"foreground {dialog.foreground()}, delivery {self.last_delivery}, "
                f"keys seen {dialog.keys}, dispatched {dialog.dispatched}")
            self.assertEqual(observed, [predicted])
        finally:
            dialog.close()

    def test_b_cancel_focused_activates_the_predicted_button(self):
        dialog = ActivationDialog(default="OK")
        try:
            self.assertTrue(dialog.focus(IDCANCEL), "Cancel could not be focused")
            target, reported, focused_handle = self._observe(dialog)
            predicted, caption = self._predicted_control(dialog, target, reported,
                                                         focused_handle)
            dialog.activations.clear()
            dialog.trace.clear()
            sent_at = time.monotonic()
            self._deliver_enter(dialog)
            self._print_trace(dialog, "B", sent_at)
            observed = [identifier for identifier, _ in dialog.activations]
            self._report("B (Enter): Cancel focused, the default is what Enter activates",
                         observed == [predicted] and predicted == IDOK,
                         f"predicted id {predicted} ({caption!r}), observed {observed}, "
                         f"kind {target.kind}, manager default {dialog.default_id()}, "
                         f"delivery {self.last_delivery}")
            self.assertEqual(predicted, IDOK)
            self.assertEqual(observed, [predicted])
        finally:
            dialog.close()

    def test_b2_space_activates_the_focused_cancel(self):
        """The other half of the matrix: Space presses the control that has the focus."""
        dialog = ActivationDialog(default="OK")
        try:
            self.assertTrue(dialog.focus(IDCANCEL), "Cancel could not be focused")
            dialog.activations.clear()
            dialog.trace.clear()
            sent_at = time.monotonic()
            sent = self._deliver("space", 0.6, dialog)
            self._print_trace(dialog, "B2", sent_at)
            observed = [identifier for identifier, _ in dialog.activations]
            self._report("B2 (Space): Cancel focused, Space activates Cancel",
                         observed == [IDCANCEL] and sent == 2,
                         f"observed {observed}, sent {sent}, "
                         f"manager default {dialog.default_id()}")
            self.assertEqual(observed, [IDCANCEL])
        finally:
            dialog.close()

    def test_b3_cancel_focused_with_cancel_as_the_default_enter_activates_cancel(self):
        """Focus and default agree, so the answer has to come from the right one.

        With Cancel focused *and* Cancel the dialog's default, a resolver that returned
        the focused control would produce the same id as one that read the dialog
        manager, and the comparison of ids would pass either way. So this asserts where
        the answer came from as well: the target's source is the dialog manager's
        DM_GETDEFID, not the focus. The timeline is printed for the same reason the B row
        prints it - what Windows did, in what order, on which thread.
        """
        from core.host import activation

        dialog = ActivationDialog(default="Cancel")
        try:
            self.assertEqual(dialog.default_id(), IDCANCEL,
                             "the fixture did not make Cancel the default")
            self.assertTrue(dialog.focus(IDCANCEL), "Cancel could not be focused")
            target, reported, focused_handle = self._observe(dialog)
            predicted, caption = self._predicted_control(dialog, target, reported,
                                                         focused_handle)
            dialog.activations.clear()
            dialog.trace.clear()
            sent_at = time.monotonic()
            self._deliver_enter(dialog)
            self._print_trace(dialog, "B3", sent_at)
            observed = [identifier for identifier, _ in dialog.activations]
            self._report("B3 (Enter): Cancel focused and Cancel the default, Enter "
                         "activates Cancel",
                         observed == [predicted] and predicted == IDCANCEL
                         and target.source == "dm_getdefid",
                         f"predicted id {predicted} ({caption!r}), observed {observed}, "
                         f"kind {target.kind}, source {target.source!r}, manager default "
                         f"{dialog.default_id()}, focused {dialog.focused_control_id()}, "
                         f"dialog foreground {dialog.foreground()}, "
                         f"delivery {self.last_delivery}")
            self.assertEqual(predicted, IDCANCEL)
            self.assertEqual(observed, [IDCANCEL])
            self.assertEqual(target.kind, activation.FROM_DIALOG_DEFAULT)
            # The point of this row: the id alone could have come from the focus.
            self.assertEqual(target.source, "dm_getdefid",
                             "the target did not come from the dialog manager, so this "
                             "row would pass with a resolver that read the focus")
            self.assertIn("default button", target.reason.lower())
        finally:
            dialog.close()

    def test_b4_cancel_focused_with_cancel_as_the_default_space_activates_cancel(self):
        """The same agreement on the Space branch, where the focus is the right answer.

        Space presses the focused control, so here the classification must name the
        focused Cancel - and the same coincidence applies in reverse: the id would match
        if the classification had read the default. The judgement's identity is asserted
        to name the button by its caption, which the default's own answer would not.
        """
        from core.host import gui as gui_module, uia

        dialog = ActivationDialog(default="Cancel")
        try:
            self.assertEqual(dialog.default_id(), IDCANCEL,
                             "the fixture did not make Cancel the default")
            self.assertTrue(dialog.focus(IDCANCEL), "Cancel could not be focused")
            self._observe(dialog)
            nodes = self.last_tree.get("nodes") or []
            # The same two sources `_observe` uses: the tree first, and the automation
            # client's focused element when no node in it reports the focus - which is
            # what the first Windows run of this row found.
            focused = next((node for node in nodes if node.get("focused")), None)
            if focused is None:
                found = uia.focused() or {}
                focused = found.get("element")
            self.assertIsNotNone(
                focused,
                "no control reports the focus: neither the control tree nor the "
                f"automation client named one (dialog focus id "
                f"{dialog.focused_control_id()})")
            judged = gui_module.classify_key(
                "space", (), focused=focused,
                window_title=str(self.last_tree.get("title") or ""),
                dialog_text=gui_module.dialog_text_of(nodes),
                source=str(self.last_tree.get("source") or "uia"))
            predicted = int(focused.get("control_id") or 0) or \
                dialog.control_id_by_caption(str(focused.get("name") or ""))
            dialog.activations.clear()
            dialog.trace.clear()
            sent_at = time.monotonic()
            sent = self._deliver("space", 0.6, dialog)
            self._print_trace(dialog, "B4", sent_at)
            observed = [identifier for identifier, _ in dialog.activations]
            self._report("B4 (Space): Cancel focused and Cancel the default, Space "
                         "activates Cancel",
                         observed == [predicted] and predicted == IDCANCEL
                         and sent == 2,
                         f"classification {judged.kind} on {judged.control!r}, "
                         f"predicted id {predicted}, observed {observed}, sent {sent}, "
                         f"manager default {dialog.default_id()}, focused "
                         f"{dialog.focused_control_id()}, delivery {self.last_delivery}")
            self.assertEqual(predicted, IDCANCEL)
            self.assertEqual(observed, [IDCANCEL])
            self.assertEqual(judged.kind, gui_module.IDENTIFIED_SAFE)
            self.assertIn("cancel", judged.control.lower(),
                          "the classification did not name the focused Cancel")
        finally:
            dialog.close()

    def test_c_real_tab_navigation_and_the_prediction_after_it(self):
        # Real Tab through SendInput, not SetFocus: the claim is about what a person
        # tabbing to another control causes. The focused window handle, its control id,
        # DM_GETDEFID and the resolver's predicted control are recorded before and
        # after the Tab, and the test reports whether the default changed, stayed or
        # moved with the focus. Nothing here assumes which of those Windows does - the
        # assertion is that the control the resolver predicted is the control Windows
        # activated, which fails whatever the default did if the prediction was wrong.
        dialog = ActivationDialog(default="OK")
        try:
            self.assertTrue(dialog.focus(100), "the edit could not be focused")
            before = self._state(dialog)
            self._deliver_tab(dialog)
            after = self._state(dialog)
            dialog.activations.clear()
            self._deliver_enter(dialog)
            observed = [identifier for identifier, _ in dialog.activations]
            focus_moved = before["focus"] != after["focus"]
            default_changed = before["default"] != after["default"]
            self._report(
                "C: real Tab moves the focus; the default and the prediction after it",
                observed == [after["predicted"]],
                f"focus {before['focus']} (hwnd {before['focus_handle']:#x}) -> "
                f"{after['focus']} (hwnd {after['focus_handle']:#x}), moved "
                f"{focus_moved}; DM_GETDEFID {before['default']} -> {after['default']}, "
                f"changed {default_changed}; predicted {before['predicted']} -> "
                f"{after['predicted']} ({after['caption']!r}, kind {after['kind']}); "
                f"Windows activated {observed}; tab sent {self.last_send_count}, "
                f"keys seen {dialog.keys}")
            # A Tab that moves nothing means the input never reached the dialog, and the
            # scenario would prove nothing.
            self.assertTrue(focus_moved,
                            "real Tab did not move the focus: the input did not arrive")
            self.assertEqual(observed, [after["predicted"]])
            if default_changed:
                # A default that moved can only have moved to the control Tab focused;
                # this asserts the relation only when Windows actually changed it.
                self.assertEqual(after["default"], after["focus"],
                                 "the default changed, so it must be the focused control")
            else:
                self.assertEqual(after["default"], before["default"],
                                 "the default did not change, so it must be the same id")
        finally:
            dialog.close()

    def test_d_a_destructive_default_is_activated_and_asks(self):
        from core.host import gui

        dialog = ActivationDialog(destructive=True)
        try:
            self.assertTrue(dialog.focus(100), "the edit could not be focused")
            target, reported, focused_handle = self._observe(dialog)
            predicted, caption = self._predicted_control(dialog, target, reported,
                                                         focused_handle)
            judged = gui.classify_key("Enter", focused=None, activation=target)
            dialog.activations.clear()
            self._deliver_enter(dialog)
            observed = [identifier for identifier, _ in dialog.activations]
            self._report("D: the destructive default Windows pressed is the one judged",
                         observed == [predicted] and predicted == ID_DELETE
                         and judged.destructive and judged.asks,
                         f"predicted id {predicted} ({caption!r}), observed {observed}, "
                         f"kind {judged.kind}, asks {judged.asks}")
            self.assertEqual(predicted, ID_DELETE)
            self.assertEqual(observed, [predicted])
            self.assertTrue(judged.asks)
        finally:
            dialog.close()

    def test_e_a_harmless_default_does_not_ask(self):
        from core.host import gui

        dialog = ActivationDialog(default="OK")
        try:
            self.assertTrue(dialog.focus(100), "the edit could not be focused")
            target, reported, focused_handle = self._observe(dialog)
            predicted, _ = self._predicted_control(dialog, target, reported,
                                                   focused_handle)
            judged = gui.classify_key("Enter", focused=None, activation=target)
            dialog.activations.clear()
            self._deliver_enter(dialog)
            observed = [identifier for identifier, _ in dialog.activations]
            self._report("E: the harmless default Windows pressed is the one judged",
                         observed == [predicted] and not judged.asks,
                         f"predicted id {predicted}, observed {observed}, "
                         f"asks {judged.asks}")
            self.assertEqual(observed, [predicted])
            self.assertFalse(judged.asks)
        finally:
            dialog.close()

    def test_g_a_multiline_edit_takes_enter_itself(self):
        dialog = ActivationDialog(default="OK", multiline=True)
        try:
            self.assertTrue(dialog.focus(100), "the multiline edit could not be focused")
            target, reported, focused_handle = self._observe(dialog)
            dialog.activations.clear()
            self._deliver_enter(dialog)
            observed = [identifier for identifier, _ in dialog.activations]
            # Two separate checks with separate names, on purpose. The first measures
            # Windows: what does Enter do in a multiline edit that carries
            # ES_WANTRETURN? The second measures this product: did the layer recognise
            # the control and decide not to activate a button? A failure in one and a
            # pass in the other is information, and averaging them into one row would
            # destroy it.
            self._report("G (Windows): Enter in a multiline edit with ES_WANTRETURN "
                         "activates no button",
                         observed == [],
                         f"observed {observed}, commands {dialog.commands}, "
                         f"keys seen {dialog.keys}")
            self._report("G (policy): the layer names that control as one that keeps Enter",
                         target.kind == "focused_text_control" and not target.asks,
                         f"kind {target.kind}, asks {target.asks}, "
                         f"style source {reported.get('focused_takes_enter_source')!r}")
            self.assertEqual(observed, [], "Windows activated a button for a control that "
                                           "keeps Enter")
            self.assertEqual(target.kind, "focused_text_control")
            self.assertFalse(target.asks)
        finally:
            dialog.close()

    def test_g2_a_multiline_edit_without_want_return_gives_enter_away(self):
        """Windows' behaviour, not the layer's: one style bit decides it.

        G and G2 differ by ES_WANTRETURN alone, so the pair says which style Windows
        reads. The layer's own rule is a separate check, in
        tests/test_phase1_gui_risk.py, and it is a policy test rather than a platform
        one.
        """
        dialog = ActivationDialog(default="OK", multiline=True, want_return=False)
        try:
            self.assertTrue(dialog.focus(100), "the multiline edit could not be focused")
            target, reported, focused_handle = self._observe(dialog)
            dialog.activations.clear()
            dialog.trace.clear()
            sent_at = time.monotonic()
            self._deliver_enter(dialog)
            self._print_trace(dialog, "G2", sent_at)
            observed = [identifier for identifier, _ in dialog.activations]
            # Windows' behaviour only: this check does not consult the resolver.
            self._report("G2 (Windows): without ES_WANTRETURN Enter activates the default",
                         observed == [IDOK],
                         f"observed {observed}, delivery {self.last_delivery}")
        finally:
            dialog.close()

    def test_h_buttons_with_no_default_are_not_guessed_at(self):
        dialog = ActivationDialog(default="OK", no_default=True)
        try:
            # The fixture proves itself before the scenario proves anything: a dialog
            # that quietly has a default would make this a test of the resolver against
            # a fixture that is not what its name says.
            self.assertEqual(dialog.default_id(), 0,
                             "the fixture's dialog reports a default button")
            self.assertTrue(dialog.focus(100), "the edit could not be focused")
            target, reported, focused_handle = self._observe(dialog)
            dialog.activations.clear()
            self._deliver_enter(dialog)
            observed = [identifier for identifier, _ in dialog.activations]
            # The fifth row of the matrix. With no default button Windows still sends
            # WM_COMMAND IDOK, so an OK button in the dialog is a real Enter target and
            # naming it is not a guess - it is the documented fallback. The fixture's own
            # assertion above proves the dialog really has no default.
            self._report("H: with no default, Enter falls back to IDOK and Windows agrees",
                         target.kind == "dialog_default"
                         and (target.control or {}).get("control_id") == IDOK,
                         f"kind {target.kind}, asks {target.asks}, "
                         f"manager default {dialog.default_id()}, "
                         f"source {reported.get('default_source')!r}, "
                         f"named {reported.get('default')}, "
                         f"reason {reported.get('reason')!r}, "
                         # What the resolver was told and what it decided, separately:
                         # the observation's reason says what the platform answered,
                         # the target's says why the layer chose. Without both, a run
                         # cannot tell "the tree was unreadable" from "the rule asked".
                         f"observation available {self.last_observation.available}, "
                         f"dialog {self.last_observation.dialog} from "
                         f"{self.last_observation.dialog_source!r}, "
                         f"buttons_present {self.last_observation.buttons_present}, "
                         f"target reason {target.reason!r}, "
                         f"buttons seen {len(self.last_buttons)} "
                         f"{[b.get('name') for b in self.last_buttons]}, "
                         f"tree {self.last_tree.get('source')!r} with "
                         f"{len(self.last_tree.get('nodes') or [])} nodes "
                         f"({self.last_tree.get('reason') or 'no reason'}), "
                         f"Windows activated {observed}")
            self.assertEqual(target.kind, "dialog_default")
            self.assertEqual((target.control or {}).get("control_id"), IDOK)
            self.assertEqual(observed, [IDOK],
                             "Windows did not activate IDOK with no default button")
        finally:
            dialog.close()

    def test_h2_a_destructive_dialog_with_no_default_asks_before_idok(self):
        """The closure brief's scenario, natively: destructive dialog, OK, no default.

        H proves Windows falls back to IDOK when a dialog has no default button, but its
        dialog is harmless, so it proves the fallback is *named* and not that a
        destructive context *asks*. D proves a destructive default asks, but its default
        is ID_DELETE, which no fallback has to name. Neither is the case that matters:
        a dialog whose only destructive words are its own title, an OK button, no default,
        and Enter activating IDOK - which is the Delete Project shape.
        """
        from core.host import gui

        dialog = ActivationDialog(destructive=True, no_default=True)
        try:
            # The fixture proves itself before the scenario proves anything: a dialog
            # that quietly has a default would make this a test of something else.
            self.assertEqual(dialog.default_id(), 0,
                             "the fixture's dialog reports a default button")
            self.assertTrue(dialog.focus(100), "the edit could not be focused")
            target, reported, focused_handle = self._observe(dialog)
            predicted, caption = self._predicted_control(dialog, target, reported,
                                                         focused_handle)
            judged = gui.classify_key("Enter", focused=None, activation=target)
            # What the OK button carries: the dialog it sits in is the only place the
            # destructive words are, and a button that lost it would read as an ordinary
            # OK. This is the carry the earlier round broke.
            named = [button for button in self.last_buttons
                     if int(button.get("control_id") or 0) == IDOK]
            self.assertTrue(named, "the tree named no OK button to carry the dialog")
            carried = str(named[0].get("dialog") or "")
            dialog.activations.clear()
            self._deliver_enter(dialog)
            observed = [identifier for identifier, _ in dialog.activations]
            self._report(
                "H2: a destructive dialog with no default asks before IDOK",
                observed == [IDOK] and predicted == IDOK and judged.destructive
                and judged.asks and "delete" in carried.casefold(),
                f"predicted {predicted} ({caption!r}), Windows activated {observed}, "
                f"kind {judged.kind}, destructive {judged.destructive}, "
                f"asks {judged.asks}, the OK button carries {carried!r}")
            self.assertEqual(observed, [IDOK],
                             "Windows did not activate IDOK with no default button")
            self.assertEqual(predicted, IDOK)
            # The kind names what the control is, and the control is destructive: the
            # grade follows the dialog the OK carries, which is the whole point of the
            # row. Asserting "dialog_default" here was wrong and the Windows job said so -
            # it reported identified_destructive, destructive True, asks True.
            self.assertEqual(judged.kind, "identified_destructive")
            self.assertTrue(judged.destructive,
                            "the destructive dialog was graded ordinary")
            self.assertTrue(judged.asks,
                            "a destructive confirmation was not sent for approval")
            self.assertIn("delete", carried.casefold(),
                          "the OK button lost the dialog it sits in")
        finally:
            dialog.close()

    def test_f_a_dialog_that_is_gone_before_activation_fails_closed(self):
        from core.host import activation
        from core.host.win32 import WindowsBackend

        dialog = ActivationDialog(default="OK")
        handle = dialog.handle
        dialog.close()
        time.sleep(0.2)
        from core.host.errors import TargetNotFound

        with self.assertRaises(TargetNotFound):
            WindowsBackend().enter_target(handle, buttons_present=True)
        target = activation.resolve(
            "Enter", (), focused=None,
            observation=activation.EnterObservation(
                available=False, buttons_present=True,
                reason=f"there is no window with handle {handle}"))
        self._report("F: a destroyed dialog is refused, and Enter asks",
                     target.asks, f"kind {target.kind}")
        self.assertTrue(target.asks)

    def test_f_an_invalid_handle_fails_closed(self):
        from core.host import activation
        from core.host.errors import TargetNotFound
        from core.host.win32 import WindowsBackend

        # The backend refuses to answer for a window that does not exist: there is
        # nothing to observe, and inventing an observation would be a guess. That is
        # its contract, and the layer above turns the refusal into an unavailable
        # observation - which is the fail-closed answer this scenario is about.
        with self.assertRaises(TargetNotFound):
            WindowsBackend().enter_target(0, buttons_present=True)
        target = activation.resolve(
            "Enter", (), focused=None,
            observation=activation.EnterObservation(
                available=False, buttons_present=True,
                reason="there is no window with handle 0"))
        self._report("F: an invalid handle is refused, and the decision asks",
                     target.asks, f"kind {target.kind}")
        self.assertTrue(target.asks)


@unittest.skipIf(_reason(), _reason() or "")
class TestRealComApartment(unittest.TestCase):
    """The apartment rules, checked against ole32 rather than against a fake.

    The unit tests prove the decision; these prove the facts the decision is made
    from, on a real COM implementation: what an uninitialised thread looks like, what
    an existing apartment looks like, that a second successful call returns S_FALSE
    and still holds a reference, that an STA call from an MTA thread returns
    RPC_E_CHANGED_MODE, and that the module's own initialisation is balanced once.
    """

    def _report(self, name: str, ok: bool, detail: str) -> None:
        print(f"{'PASS' if ok else 'FAIL'} com: {name} - {detail}")

    _said_who_initialised = False

    def setUp(self):
        from core.host import uia

        if not TestRealComApartment._said_who_initialised:
            TestRealComApartment._said_who_initialised = True
            print(f"NOTE com: the main thread's apartment - at import "
                  f"{APARTMENT_AT_IMPORT}, after importing comtypes "
                  f"{APARTMENT_AFTER_COMTYPES}, now {uia._apartment_type()[0]}")
        self.apartment_before = uia._apartment_type()[0]
        self.addCleanup(self._restore_main_thread)

    def _restore_main_thread(self):
        from core.host import uia

        if uia._state().owned:
            uia.release_thread()
        self.assertEqual(uia._apartment_type()[0], self.apartment_before,
                         "this test left the main thread in another apartment")

    def _thread_with_an_apartment(self, work):
        """Run `work` on a thread that has an apartment before the call under test.

        This used to force the thread to "none" by dropping references in a loop and put
        them back afterwards. Two things were wrong with that: the loop is a guess at the
        reference count, and it silently fails to restore on a machine where the apartment
        type reports "mta" for a thread with no apartment. A thread is now given an
        apartment the way any code would give it one - by asking - and gives it back in a
        `finally`, which is exact.
        """
        from core.host import uia

        def run():
            code = uia._coinitialize_ex()
            try:
                return work()
            finally:
                if code in (uia.S_OK, uia.S_FALSE):
                    uia._co_uninitialize()

        return self._thread(run)

    def _thread(self, work):
        import threading

        seen = {}

        def run():
            try:
                seen["result"] = work()
            except Exception as exc:  # noqa: BLE001 - the reason is the result
                seen["error"] = f"{type(exc).__name__}: {exc}"

        thread = threading.Thread(target=run)
        thread.start()
        thread.join(30)
        return seen

    def test_an_existing_apartment_is_used_and_not_owned(self):
        from core.host import uia

        seen = self._thread_with_an_apartment(
            lambda: assert_an_existing_apartment_is_used_and_not_owned(self, uia))
        self.assertNotIn("error", seen, seen.get("error"))
        kind, reason = seen["result"]
        self._report("this thread already has an apartment and the module owns none",
                     True, f"kind {kind}, owned {uia._state().owned}, reason {reason!r}")

    def test_an_uninitialised_thread_is_initialised_and_balanced_once(self):
        from core.host import uia

        def work():
            ok, reason = uia.ensure_apartment()
            owned = uia._state().owned
            uia.release_thread()
            # Whether the count reached zero is proved by asking for an apartment again:
            # a thread whose apartment is gone answers S_OK, one that still holds a
            # reference answers S_FALSE. The type string is not evidence here - this is
            # the machine where it reports "mta" for a thread with no apartment at all.
            probe = uia._coinitialize_ex()
            if probe in (uia.S_OK, uia.S_FALSE):
                uia._co_uninitialize()      # give back the probe's own reference
            return ok, owned, probe, reason

        seen = self._thread(work)
        self.assertNotIn("error", seen, seen.get("error"))
        ok, owned, probe, reason = seen["result"]
        self._report("a fresh thread initialises once and gives the apartment back",
                     ok and owned and probe == uia.S_OK,
                     f"ensure_apartment {ok} owned {owned}, then CoInitializeEx after the "
                     f"release returned 0x{probe & 0xFFFFFFFF:08X} ({reason})")
        self.assertTrue(ok, reason)
        self.assertTrue(owned, "the apartment this module created was not owned")
        self.assertEqual(probe, uia.S_OK,
                         "the apartment was still held after the module released it: "
                         "CoInitializeEx answered S_FALSE, so a reference remained")

    def test_a_second_successful_call_returns_s_false_and_holds_a_reference(self):
        from core.host import uia

        def work():
            first = uia._coinitialize_ex()
            second = uia._coinitialize_ex()
            state = uia._state()
            state.owned = True          # the reference the module owes for its call
            uia.release_thread()        # gives that one back
            still_held = uia._coinitialize_ex()   # S_FALSE: one reference remained
            if still_held in (uia.S_OK, uia.S_FALSE):
                uia._co_uninitialize()  # the probe's own reference
            uia._co_uninitialize()      # the reference the first call took
            gone = uia._coinitialize_ex()         # S_OK: the count reached zero
            if gone in (uia.S_OK, uia.S_FALSE):
                uia._co_uninitialize()
            return first, second, still_held, gone

        seen = self._thread(work)
        self.assertNotIn("error", seen, seen.get("error"))
        first, second, still_held, gone = seen["result"]
        self._report("S_FALSE is a successful call that still holds a reference",
                     first == uia.S_OK and second == uia.S_FALSE
                     and still_held == uia.S_FALSE and gone == uia.S_OK,
                     f"first 0x{first & 0xFFFFFFFF:08X}, "
                     f"second 0x{second & 0xFFFFFFFF:08X}, after one release the probe "
                     f"answered 0x{still_held & 0xFFFFFFFF:08X}, after both "
                     f"0x{gone & 0xFFFFFFFF:08X}")
        self.assertEqual(second, uia.S_FALSE, "the second call did not return S_FALSE")
        self.assertEqual(still_held, uia.S_FALSE,
                         "one release dropped an apartment that was still held")
        self.assertEqual(gone, uia.S_OK,
                         "the second release did not bring the count to zero")

    def test_a_multi_threaded_apartment_is_refused(self):
        from core.host import uia

        def work():
            code = int(uia._ole32().CoInitializeEx(None, 0x0))  # COINIT_MULTITHREADED
            kind, _ = uia._apartment_type()
            ok, reason = uia.ensure_apartment()
            uia._co_uninitialize()
            return code, kind, ok, reason

        seen = self._thread(work)
        self.assertNotIn("error", seen, seen.get("error"))
        code, kind, ok, reason = seen["result"]
        self._report("an MTA thread is refused with a reason",
                     code == 0 and kind == "mta" and not ok,
                     f"CoInitializeEx 0x{code & 0xFFFFFFFF:08X}, kind {kind}, ok {ok}, "
                     f"reason {reason!r}")
        self.assertEqual(kind, "mta")
        self.assertFalse(ok)

    def test_an_sta_call_from_an_mta_thread_is_rpc_e_changed_mode(self):
        from core.host import uia

        def work():
            uia._ole32().CoInitializeEx(None, 0x0)   # this thread becomes an MTA
            code = uia._coinitialize_ex()            # an STA call cannot change it
            uia._co_uninitialize()
            return code

        seen = self._thread(work)
        self.assertNotIn("error", seen, seen.get("error"))
        code = seen["result"]
        self._report("an STA call from an MTA thread returns RPC_E_CHANGED_MODE",
                     code == uia.RPC_E_CHANGED_MODE,
                     f"0x{code & 0xFFFFFFFF:08X}, expected "
                     f"0x{uia.RPC_E_CHANGED_MODE & 0xFFFFFFFF:08X}")
        self.assertEqual(code, uia.RPC_E_CHANGED_MODE)

    def test_repeated_access_reuses_one_object_and_leaves_the_apartment_alone(self):
        from core.host import uia

        def work():
            # The comparison happens here, on the thread that made the objects, and only
            # plain values leave. A CUIAutomation is apartment-bound: handing it to the
            # caller and letting this thread end leaves references whose apartment no
            # longer exists, and releasing one of those from a thread with no apartment
            # is what aborted the whole Windows suite in CI on 2026-12-23 - exit code 1,
            # no traceback. The object never crosses a thread now.
            import os
            print(f"diag com: worker thread {threading.get_ident()}", flush=True)
            first = uia._automation()
            print(f"diag com: first object created, apartment "
                  f"{uia._apartment_type()[0]}", flush=True)
            kind_before, _ = uia._apartment_type()
            second = uia._automation()
            third = uia._automation()
            kind_after, _ = uia._apartment_type()
            print(f"diag com: three objects, same {first is third}, apartment "
                  f"{kind_before} -> {kind_after}, process {os.getpid()}", flush=True)
            return {"same": first is second is third, "kind_before": kind_before,
                    "kind_after": kind_after}

        seen = self._thread(work)
        self.assertNotIn("error", seen, seen.get("error"))
        result = seen["result"]
        self._report("repeated access reuses one object and leaves the apartment alone",
                     result["same"] and result["kind_before"] == result["kind_after"],
                     f"same object {result['same']}, apartment "
                     f"{result['kind_before']} -> {result['kind_after']}")
        self.assertTrue(result["same"])

    def test_two_threads_get_two_objects_and_never_share_one(self):
        from core.host import uia

        # Both objects exist at the same moment, and neither leaves its thread. A
        # barrier is what makes that true: reading one id, letting that thread end and
        # then reading the other compares two dead objects, and the allocator is free to
        # hand the second one the first one's address - which is a test that fails for
        # the wrong reason, or passes for one.
        both = threading.Barrier(2, timeout=60)
        ids: dict = {}
        errors: dict = {}

        def work(name):
            try:
                obj = uia._automation()
                ids[name] = id(obj)
                both.wait()          # the other worker's object exists by now
            except BaseException as exc:  # noqa: BLE001 - the reason is the result
                errors[name] = f"{type(exc).__name__}: {exc}"
                try:
                    both.abort()
                except Exception:  # noqa: BLE001 - an aborted barrier is the report
                    pass

        threads = [threading.Thread(target=work, args=(name,))
                   for name in ("one", "two")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
        self.assertEqual(errors, {}, errors)
        self.assertEqual(sorted(ids), ["one", "two"], ids)
        self._report("two worker threads get two automation objects",
                     ids["one"] != ids["two"], f"{ids['one']} vs {ids['two']}")
        self.assertNotEqual(ids["one"], ids["two"])

    def test_a_thread_that_ends_leaves_this_thread_untouched(self):
        from core.host import uia

        def work():
            uia._automation()
            kind, _ = uia._apartment_type()
            return {"kind": kind, "owned": uia._state().owned}

        seen, reason = assert_a_finished_thread_leaves_this_thread_untouched(
            self, uia, lambda: self._thread(work))
        self._report("a finished thread leaves this thread's apartment usable", True,
                     f"worker {seen['result']}, main thread reason {reason!r}")


def main() -> int:
    """Run every check, print one line each, and print a single verdict."""
    if _reason():
        print(f"SKIP uia acceptance: {_reason()}")
        return 2
    loader = unittest.TestLoader()
    suite = unittest.TestSuite([
        loader.loadTestsFromTestCase(TestRealUiAutomation),
        loader.loadTestsFromTestCase(TestRealComApartment),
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


def load_tests(loader, tests, pattern):
    """Discovery must collect nothing from this file; the module's runner is how it runs.

    Why: these checks need the dialog they create to hold the foreground, because
    `SendInput` delivers to whatever has it. Inside a 2178-test process something else
    usually does. On 2026-12-23 the whole Windows suite ran this module and
    `test_a_edit_focused_activates_the_predicted_default` saw its dialog receive no
    `WM_COMMAND` at all, while the same check passed standalone on the same runner
    eighteen seconds earlier in the same job (run 147).

    So it runs as its own gating step, on every push, on the Windows job:
    `.github/workflows/ci.yml` installs comtypes and runs
    `python -m tests.test_phase1_uia_windows`. That step fails the job when a check
    fails, and reports a skip as a skip with its reason rather than as a pass. The
    exclusion hides nothing: the same 34 checks are a gate in that step, and a reader
    can confirm it there - the workflow file and this docstring are the two places.

    Use `python -m tests.test_phase1_uia_windows` to run it.
    """
    return unittest.TestSuite()


class TestTheSequenceThatAbortedTheSuite(unittest.TestCase):
    """The COM sequence up to the crossing, run where a crash can be reported.

    On 2026-12-23 the whole Windows suite aborted - exit code 1, no traceback, no
    summary - inside `TestRealComApartment`, at
    `test_repeated_access_reuses_one_object_and_leaves_the_apartment_alone`, once
    comtypes was installed in CI. The same module run on its own passed 34/34. The
    cause was the objects being carried back to a main thread that had no apartment by
    then; the crossing is what killed the process, and it is not reproduced here.

    What is checked is the part that can be: the same sequence in a child interpreter,
    one line per step, so that a crash shows up as a failing test with the last line it
    reached rather than as a test that never finishes. This test does not claim it would
    have caught the abort, and it must not be read as proving the crossing is safe.
    """

    def test_the_repeated_access_sequence_finishes_in_a_child_process(self):
        reason = _reason()
        if reason:
            self.skipTest(reason)
        import subprocess
        from pathlib import Path

        root = Path(__file__).resolve().parent.parent
        done = subprocess.run([sys.executable, "-m", "tests.com_probe"],
                              capture_output=True, text=True, timeout=300, cwd=str(root))
        output = (done.stdout or "") + (done.stderr or "")
        self.assertEqual(done.returncode, 0,
                         f"the child exited {done.returncode}:\n{output}")
        self.assertIn("PROBE OK", done.stdout, output)


class TestTheComparisonIsOfTheResolversAnswer(unittest.TestCase):
    """The mutation the reviewer used, as a test that runs everywhere.

    A comparison that reads the platform's own answer proves the platform agrees with
    itself. These two tests change only `target.control` - keeping the kind, keeping
    everything else - and require the predicted id to change with it. They are the
    reason the native scenarios can be trusted to fail when the resolver names the
    wrong control.
    """

    class _Dialog:
        def __init__(self, captions):
            self.captions = dict(captions)

        def control_id_of(self, handle):
            return {111: IDOK, 222: IDCANCEL, 333: ID_DELETE}.get(int(handle), 0)

        def control_id_by_caption(self, caption):
            for identifier, text in self.captions.items():
                if str(text).casefold() == str(caption or "").casefold():
                    return identifier
            return 0

    def test_a_node_with_a_control_id_is_read_from_the_node(self):
        from core.host import activation

        target = activation.ActivationTarget(
            kind=activation.FROM_DIALOG_DEFAULT,
            control={"name": "Delete", "control_id": ID_DELETE})
        identifier, caption = predicted_control(target, self._Dialog({}), {})
        self.assertEqual((identifier, caption), (ID_DELETE, "Delete"))

    def test_a_node_with_a_handle_is_read_through_its_handle(self):
        from core.host import activation

        target = activation.ActivationTarget(
            kind=activation.FROM_FOCUS, control={"name": "Cancel", "handle": 222})
        identifier, _ = predicted_control(target, self._Dialog({}), {})
        self.assertEqual(identifier, IDCANCEL)

    def test_a_node_with_only_a_caption_is_matched_to_the_dialog(self):
        from core.host import activation

        dialog = self._Dialog({IDOK: "OK", IDCANCEL: "Cancel"})
        target = activation.ActivationTarget(kind=activation.FROM_FOCUS,
                                             control={"name": "Cancel"})
        identifier, _ = predicted_control(target, dialog, {})
        self.assertEqual(identifier, IDCANCEL)

    def test_mutating_only_the_named_control_changes_the_prediction(self):
        # The reviewer's mutation: same kind, same platform observation, a different
        # control. The prediction must follow the resolver, not the platform.
        from core.host import activation

        dialog = self._Dialog({IDOK: "OK", ID_DELETE: "Delete"})
        reported = {"default": {"name": "OK", "control_id": IDOK}}
        honest = activation.ActivationTarget(
            kind=activation.FROM_DIALOG_DEFAULT,
            control={"name": "OK", "control_id": IDOK})
        mutated = activation.ActivationTarget(
            kind=activation.FROM_DIALOG_DEFAULT,
            control={"name": "Delete", "control_id": ID_DELETE})
        self.assertEqual(predicted_control(honest, dialog, reported)[0], IDOK)
        self.assertEqual(predicted_control(mutated, dialog, reported)[0], ID_DELETE)
        self.assertNotEqual(predicted_control(honest, dialog, reported)[0],
                            predicted_control(mutated, dialog, reported)[0])

    def test_a_target_that_asks_predicts_nothing(self):
        from core.host import activation

        target = activation.ActivationTarget(kind=activation.UNKNOWN)
        self.assertEqual(predicted_control(target, self._Dialog({}), {}), (None, ""))
